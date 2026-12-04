from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core import signing
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.utils import timezone

from Food.forms import FoodPostForm
from .models import (
    CustomUser,
    Delivery,
    DonorProfile,
    FoodPost,
    FoodRequest,
    NGOProfile,
    VolunteerProfile,
)
from Food.services.matching import FoodMatcher, NGOMatchingService
from users.forms import (
    CustomLoginForm,
    CustomRegistrationForm,
    NGOProfileForm,
    NGORecommendationFilterForm,
    ProfileUpdateForm,
)
from delivery.services.notification import notify

MEAL_ESTIMATE_KG = Decimal("0.4")
EMAIL_VERIFICATION_SALT = "annasetu.email-verification"
EMAIL_VERIFICATION_MAX_AGE = 60 * 60 * 24


def _require_role(request, allowed_roles):
    if request.user.role not in allowed_roles:
        messages.error(request, "You do not have permission to access this page.")
        return redirect("dashboard")
    return None


def _get_email_verification_user(token):
    try:
        payload = signing.loads(
            token,
            salt=EMAIL_VERIFICATION_SALT,
            max_age=EMAIL_VERIFICATION_MAX_AGE,
        )
    except (signing.BadSignature, TypeError, ValueError):
        return None
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("user_id"), int)
        or not isinstance(payload.get("email"), str)
    ):
        return None
    try:
        return CustomUser.objects.get(
            pk=payload["user_id"],
            email__iexact=payload["email"],
        )
    except CustomUser.DoesNotExist:
        return None


def _send_email_verification(request, user):
    token = signing.dumps(
        {"user_id": user.pk, "email": user.email},
        salt=EMAIL_VERIFICATION_SALT,
    )
    verification_url = request.build_absolute_uri(
        reverse("verify_email", kwargs={"token": token})
    )
    if settings.DEBUG:
        request.session["local_email_verification_url"] = verification_url
    return notify(
        recipient=user.email,
        subject="Verify your Annasetu email address",
        message=(
            "Confirm your email address using this link within 24 hours:\n\n"
            f"{verification_url}\n"
        ),
        method="email",
    )


def _send_notification(request, **notification):
    if not notify(**notification):
        messages.warning(
            request,
            "The action completed, but its email notification could not be sent. "
            "Please contact the recipient directly.",
        )


# PUBLIC
def home_view(request):
    stats = FoodMatcher().get_stats()
    return render(request, "home.html", {"stats": stats})


@require_GET
def service_worker_view(request):
    worker_path = settings.BASE_DIR / "static" / "js" / "service-worker.js"
    with worker_path.open(encoding="utf-8") as worker_file:
        response = HttpResponse(
            worker_file.read(),
            content_type="application/javascript",
        )
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


def transparency_view(request):
    stats = FoodMatcher().get_stats()
    delivered_posts = FoodPost.objects.filter(
        status=FoodPost.StatusChoices.DELIVERED
    )
    recorded_weight_kg = delivered_posts.filter(
        weight_kg__isnull=False
    ).aggregate(total=Sum("weight_kg"))["total"]
    estimated_meals = (
        recorded_weight_kg / MEAL_ESTIMATE_KG
        if recorded_weight_kg is not None
        else None
    )
    total_users = CustomUser.objects.count()
    volunteer_count = CustomUser.objects.filter(
        role=CustomUser.RoleChoices.VOLUNTEER,
        is_active=True,
    ).count()
    donor_count = CustomUser.objects.filter(
        role=CustomUser.RoleChoices.DONOR,
        is_active=True,
    ).count()
    ngo_count = CustomUser.objects.filter(
        role=CustomUser.RoleChoices.NGO,
        is_active=True,
    ).count()
    completed_deliveries = Delivery.objects.filter(is_confirmed=True).count()
    recent_deliveries = Delivery.objects.filter(
        is_confirmed=True,
        delivered_at__isnull=False,
    ).order_by("-delivered_at")[:8]
    trend_start = timezone.now() - timedelta(days=365)
    monthly_delivery_trends = list(
        Delivery.objects.filter(
            is_confirmed=True,
            delivered_at__gte=trend_start,
        )
        .annotate(month=TruncMonth("delivered_at"))
        .values("month")
        .annotate(
            delivery_count=Count("pk"),
            recorded_weight_kg=Sum("food_request__food_post__weight_kg"),
        )
        .order_by("month")
    )
    for month in monthly_delivery_trends:
        weight = month["recorded_weight_kg"]
        month["estimated_meals"] = (
            weight / MEAL_ESTIMATE_KG if weight is not None else None
        )
    category_statistics = list(
        delivered_posts.values("category")
        .annotate(
            delivered_posts=Count("pk"),
            recorded_weight_kg=Sum("weight_kg"),
        )
        .order_by("category")
    )
    for category in category_statistics:
        category["label"] = FoodPost.CategoryChoices(category["category"]).label

    context = {
        "stats": stats,
        "total_users": total_users,
        "donor_count": donor_count,
        "volunteer_count": volunteer_count,
        "ngo_count": ngo_count,
        "completed_deliveries": completed_deliveries,
        "recent_deliveries": recent_deliveries,
        "recorded_weight_kg": recorded_weight_kg,
        "estimated_meals": estimated_meals,
        "monthly_delivery_trends": monthly_delivery_trends,
        "category_statistics": category_statistics,
    }
    return render(request, "transparency.html", context)


# PUBLIC MAP & LEADERBOARD
def food_map_view(request):
    now = timezone.now()
    recommended_only = request.GET.get("recommended") == "1"
    if recommended_only:
        if not request.user.is_authenticated:
            messages.info(request, "Log in as an NGO to view your recommended donation map.")
            return redirect("login")
        if request.user.role != CustomUser.RoleChoices.NGO:
            messages.error(request, "Only NGOs can view their recommendation map.")
            return redirect("dashboard")
        matching_service = NGOMatchingService(now=now)
        try:
            ngo_profile = request.user.ngo_profile
        except NGOProfile.DoesNotExist:
            ngo_profile = None
        recommended_post_ids = [
            item.food_post.pk
            for item in matching_service.recommendations_for_ngo(
                ngo_profile,
                exclude_post_ids=FoodRequest.objects.filter(
                    ngo=request.user
                ).values_list("food_post_id", flat=True),
            )
        ]
    else:
        recommended_post_ids = None

    posts = FoodPost.objects.filter(
        status=FoodPost.StatusChoices.AVAILABLE,
        latitude__isnull=False,
        longitude__isnull=False,
        latitude__gte=-90,
        latitude__lte=90,
        longitude__gte=-180,
        longitude__lte=180,
        expiry_time__gt=now,
    )
    if recommended_post_ids is not None:
        posts = posts.filter(pk__in=recommended_post_ids)
    posts = posts.only(
        "title",
        "latitude",
        "longitude",
        "quantity",
        "category",
        "expiry_time",
    )
    map_posts = [
        {
            "latitude": round(float(post.latitude), 2),
            "longitude": round(float(post.longitude), 2),
            "title": post.title,
            "quantity": post.quantity,
            "category": post.category,
            "category_label": post.get_category_display(),
            "expires_at": post.expiry_time.isoformat(),
        }
        for post in posts
    ]
    return render(
        request,
        "food_map.html",
        {
            "posts": map_posts,
            "recommended_only": recommended_only,
            "recommendation_count": len(recommended_post_ids or []),
        },
    )


def leaderboard_view(request):
    donors = CustomUser.objects.filter(role=CustomUser.RoleChoices.DONOR)
    donor_rows = []
    for user in donors:
        profile = DonorProfile.objects.filter(user=user).first()
        delivered = FoodPost.objects.filter(donor=user, status=FoodPost.StatusChoices.DELIVERED).count()
        donor_rows.append({
            "user": user,
            "trust_score": profile.trust_score if profile else 0,
            "activity": delivered,
        })
    donor_rows.sort(key=lambda r: r["activity"], reverse=True)
    donor_rows_trust = sorted(donor_rows, key=lambda r: r["trust_score"], reverse=True)

    volunteers = CustomUser.objects.filter(role=CustomUser.RoleChoices.VOLUNTEER)
    volunteer_rows = []
    for user in volunteers:
        profile = VolunteerProfile.objects.filter(user=user).first()
        delivered = Delivery.objects.filter(volunteer=user, is_confirmed=True).count()
        volunteer_rows.append({
            "user": user,
            "trust_score": profile.trust_score if profile else 0,
            "activity": delivered,
        })
    volunteer_rows.sort(key=lambda r: r["activity"], reverse=True)
    volunteer_rows_trust = sorted(volunteer_rows, key=lambda r: r["trust_score"], reverse=True)

    context = {
        "donor_activity": donor_rows,
        "donor_trust": donor_rows_trust,
        "volunteer_activity": volunteer_rows,
        "volunteer_trust": volunteer_rows_trust,
    }
    return render(request, "leaderboard.html", context)


# AUTH
def register_view(request):
    if request.user.is_authenticated:
        return redirect(request.user.get_dashboard_url())

    if request.method == "POST":
        form = CustomRegistrationForm(request.POST, request.FILES)
        if form.is_valid():
            user = form.save(commit=False)
            user.email_verified = False
            user.save()
            if user.role == CustomUser.RoleChoices.DONOR:
                DonorProfile.objects.get_or_create(user=user)
            elif user.role == CustomUser.RoleChoices.NGO:
                NGOProfile.objects.get_or_create(user=user)
            elif user.role == CustomUser.RoleChoices.VOLUNTEER:
                VolunteerProfile.objects.get_or_create(user=user)
            email_sent = _send_email_verification(request, user)
            if email_sent:
                messages.success(
                    request,
                    "Account created. Check your email to verify it before logging in.",
                )
            else:
                messages.error(
                    request,
                    "Your account was created, but the verification email could not "
                    "be sent. Contact platform support before trying to log in.",
                )
            return redirect("login")
    else:
        form = CustomRegistrationForm()

    return render(request, "auth/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect(request.user.get_dashboard_url())

    form = CustomLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"]
        password = form.cleaned_data["password"]
        user = authenticate(request, username=identifier, password=password)
        if user is not None:
            login(request, user)
            messages.success(request, "Login successful.")
            return redirect(user.get_dashboard_url())
        candidate = CustomUser.objects.filter(email__iexact=identifier).first()
        if candidate is None:
            candidate = CustomUser.objects.filter(phone_number=identifier).first()
        if (
            candidate is not None
            and candidate.is_active
            and not candidate.email_verified
            and candidate.check_password(password)
        ):
            if _send_email_verification(request, candidate):
                messages.error(
                    request,
                    "Please verify your email before logging in. A fresh verification "
                    "link has been sent.",
                )
            else:
                messages.error(
                    request,
                    "Please verify your email before logging in. The verification "
                    "email could not be sent; try again later.",
                )
        else:
            messages.error(request, "Invalid email/phone or password.")

    return render(
        request,
        "auth/login.html",
        {
            "form": form,
            "development_verification_url": request.session.pop(
                "local_email_verification_url",
                None,
            ),
        },
    )


@require_http_methods(["GET", "POST"])
def verify_email(request, token):
    user = _get_email_verification_user(token)
    if user is None:
        messages.error(request, "This verification link is invalid or has expired.")
        return redirect("login")
    if user.email_verified:
        messages.info(request, "This email address is already verified.")
        return redirect("login")
    if request.method == "POST":
        user.email_verified = True
        user.save(update_fields=["email_verified"])
        messages.success(request, "Email verified. You can now log in.")
        return redirect("login")
    return render(request, "auth/verify_email.html", {"email": user.email, "token": token})


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "Logged out successfully.")
    return redirect("login")


@login_required
def dashboard_redirect(request):
    return redirect(request.user.get_dashboard_url())


@login_required
def profile_view(request):
    ngo_profile = None
    ngo_profile_form = None
    if request.user.role == CustomUser.RoleChoices.NGO:
        ngo_profile, _ = NGOProfile.objects.get_or_create(user=request.user)

    if request.method == "POST" and request.POST.get("form_type") == "ngo_matching":
        form = ProfileUpdateForm(instance=request.user)
        ngo_profile_form = NGOProfileForm(
            request.POST,
            instance=ngo_profile,
        )
        if ngo_profile_form.is_valid():
            ngo_profile_form.save()
            messages.success(request, "NGO matching profile updated.")
            return redirect("profile")
    elif request.method == "POST":
        form = ProfileUpdateForm(request.POST, request.FILES, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Profile updated successfully.")
            return redirect("profile")
        if ngo_profile is not None:
            ngo_profile_form = NGOProfileForm(instance=ngo_profile)
    else:
        form = ProfileUpdateForm(instance=request.user)
        if ngo_profile is not None:
            ngo_profile_form = NGOProfileForm(instance=ngo_profile)

    return render(
        request,
        "auth/profile.html",
        {
            "form": form,
            "ngo_profile_form": ngo_profile_form,
        },
    )


# DONOR
@login_required
def donor_dashboard(request):
    denied = _require_role(request, [CustomUser.RoleChoices.DONOR])
    if denied:
        return denied

    posts = (
        FoodPost.objects.filter(donor=request.user)
        .annotate(
            request_count=Count("requests"),
            pending_requests_count=Count(
                "requests",
                filter=Q(requests__status=FoodRequest.StatusChoices.PENDING),
            ),
            approved_requests_count=Count(
                "requests",
                filter=Q(requests__status=FoodRequest.StatusChoices.APPROVED),
            ),
            rejected_requests_count=Count(
                "requests",
                filter=Q(requests__status=FoodRequest.StatusChoices.REJECTED),
            ),
        )
        .order_by("-created_at")
    )
    request_totals = FoodRequest.objects.filter(
        food_post__donor=request.user,
    ).aggregate(
        pending=Count("pk", filter=Q(status=FoodRequest.StatusChoices.PENDING)),
        approved=Count("pk", filter=Q(status=FoodRequest.StatusChoices.APPROVED)),
        rejected=Count("pk", filter=Q(status=FoodRequest.StatusChoices.REJECTED)),
    )

    total_posts = posts.count()
    active_posts = posts.filter(status=FoodPost.StatusChoices.AVAILABLE).count()
    delivered_posts = posts.filter(status=FoodPost.StatusChoices.DELIVERED).count()
    expired_posts = posts.filter(status=FoodPost.StatusChoices.EXPIRED).count()
    post_page = Paginator(posts, 12).get_page(request.GET.get("page"))
    page_posts = list(post_page.object_list)
    suitable_ngo_counts = NGOMatchingService().suitable_ngo_counts(page_posts)
    for post in page_posts:
        post.suitable_ngo_count = suitable_ngo_counts.get(post.pk, 0)

    context = {
        "posts": page_posts,
        "post_page": post_page,
        "total_posts": total_posts,
        "active_posts": active_posts,
        "delivered_posts": delivered_posts,
        "expired_posts": expired_posts,
        "stats": {
            "total": total_posts,
            "active": active_posts,
            "delivered": delivered_posts,
            "expired": expired_posts,
        },
        "pending_count": request_totals["pending"],
        "approved_request_count": request_totals["approved"],
        "rejected_request_count": request_totals["rejected"],
        "donor_profile": DonorProfile.objects.filter(user=request.user).first(),
    }
    return render(request, "donor/dashboard.html", context)


@login_required
def add_food_post(request):
    denied = _require_role(request, [CustomUser.RoleChoices.DONOR])
    if denied:
        return denied

    if request.method == "POST":
        form = FoodPostForm(request.POST, request.FILES)
        if form.is_valid():
            post = form.save(commit=False)
            post.donor = request.user
            post.latitude = request.POST.get("latitude") or None
            post.longitude = request.POST.get("longitude") or None
            post.save()
            messages.success(request, "Food post created.")
            return redirect("donor_dashboard")
    else:
        form = FoodPostForm()

    return render(request, "donor/add_food.html", {"form": form})


@login_required
def edit_food_post(request, pk):
    denied = _require_role(request, [CustomUser.RoleChoices.DONOR])
    if denied:
        return denied

    post = get_object_or_404(FoodPost, pk=pk, donor=request.user)
    blocked_statuses = [FoodPost.StatusChoices.CLAIMED, FoodPost.StatusChoices.DELIVERED]
    if post.status in blocked_statuses:
        messages.warning(request, "Claimed or delivered posts cannot be edited.")
        return redirect("donor_dashboard")

    if request.method == "POST":
        form = FoodPostForm(request.POST, request.FILES, instance=post)
        if form.is_valid():
            post = form.save(commit=False)
            latitude = request.POST.get("latitude")
            longitude = request.POST.get("longitude")
            if latitude:
                post.latitude = latitude
            if longitude:
                post.longitude = longitude
            post.save()
            messages.success(request, "Food post updated.")
            return redirect("donor_dashboard")
    else:
        form = FoodPostForm(instance=post)

    return render(request, "donor/edit_food.html", {"form": form, "post": post})


@login_required
def delete_food_post(request, pk):
    denied = _require_role(request, [CustomUser.RoleChoices.DONOR])
    if denied:
        return denied

    post = get_object_or_404(FoodPost, pk=pk, donor=request.user)
    blocked_statuses = [FoodPost.StatusChoices.CLAIMED, FoodPost.StatusChoices.DELIVERED]
    if post.status in blocked_statuses:
        messages.warning(request, "Claimed or delivered posts cannot be deleted.")
    else:
        post.delete()
        messages.success(request, "Food post deleted.")
    return redirect("donor_dashboard")


@login_required
def donor_requests(request):
    denied = _require_role(request, [CustomUser.RoleChoices.DONOR])
    if denied:
        return denied

    all_requests = FoodRequest.objects.filter(food_post__donor=request.user).select_related(
        "ngo",
        "food_post",
    )
    pending_requests = all_requests.filter(status=FoodRequest.StatusChoices.PENDING)
    approved_requests = all_requests.filter(status=FoodRequest.StatusChoices.APPROVED)
    rejected_requests = all_requests.filter(status=FoodRequest.StatusChoices.REJECTED)
    completed_requests = all_requests.filter(status=FoodRequest.StatusChoices.COMPLETED)

    return render(
        request,
        "donor/requests.html",
        {
            "all_requests": all_requests,
            "pending_requests": pending_requests,
            "approved_requests": approved_requests,
            "rejected_requests": rejected_requests,
            "completed_requests": completed_requests,
            "pending_count": pending_requests.count(),
        },
    )


@login_required
def handle_request(request, pk):
    denied = _require_role(request, [CustomUser.RoleChoices.DONOR])
    if denied:
        return denied

    if request.method != "POST":
        messages.error(request, "Invalid request method.")
        return redirect("donor_requests")

    food_request = get_object_or_404(
        FoodRequest,
        pk=pk,
        food_post__donor=request.user,
    )
    action = request.POST.get("action")

    if action == "approve":
        try:
            delivery = food_request.approve()
        except ValidationError as error:
            messages.error(request, "; ".join(error.messages))
            return redirect("donor_requests")
        _send_notification(
            request,
            recipient=food_request.ngo.email,
            subject="Food Request Approved",
            message=(
                f"Your request for '{food_request.food_post.title}' was approved. "
                "A delivery verification code will be shared after pickup."
            ),
            method="email",
        )
        messages.success(request, "Request approved.")
    elif action == "reject":
        try:
            food_request.reject()
        except ValidationError as error:
            messages.error(request, "; ".join(error.messages))
            return redirect("donor_requests")
        _send_notification(
            request,
            recipient=food_request.ngo.email,
            subject="Food Request Rejected",
            message=f"Your request for '{food_request.food_post.title}' was rejected.",
            method="email",
        )
        messages.warning(request, "Request rejected.")
    else:
        messages.error(request, "Unknown action.")

    return redirect("donor_requests")


def _filter_recommendations(recommendations, filters, now):
    filtered = recommendations
    category = filters.get("category")
    if category:
        filtered = [
            item for item in filtered if item.food_post.category == category
        ]
    max_distance = filters.get("max_distance_km")
    if max_distance is not None:
        filtered = [
            item for item in filtered if item.distance_km <= float(max_distance)
        ]
    minimum_quantity = filters.get("quantity_min")
    if minimum_quantity is not None:
        filtered = [
            item for item in filtered if item.food_post.quantity >= minimum_quantity
        ]
    maximum_quantity = filters.get("quantity_max")
    if maximum_quantity is not None:
        filtered = [
            item for item in filtered if item.food_post.quantity <= maximum_quantity
        ]
    expiry_hours = filters.get("expiry_within_hours")
    if expiry_hours:
        cutoff = now + timedelta(hours=int(expiry_hours))
        filtered = [
            item for item in filtered if item.food_post.expiry_time <= cutoff
        ]
    return filtered


# NGO
@login_required
def ngo_dashboard(request):
    denied = _require_role(request, [CustomUser.RoleChoices.NGO])
    if denied:
        return denied

    matcher = FoodMatcher()
    matching_service = NGOMatchingService()
    expiring = matcher.get_expiring_soon(6)
    requested_post_ids = set(
        FoodRequest.objects.filter(ngo=request.user).values_list("food_post_id", flat=True)
    )
    try:
        ngo_profile = request.user.ngo_profile
    except NGOProfile.DoesNotExist:
        ngo_profile = None

    filter_form = NGORecommendationFilterForm(
        request.GET or None,
        max_distance_km=settings.NGO_MATCHING_MAX_DISTANCE_KM,
    )
    filter_values = {}
    if request.GET and filter_form.is_valid():
        filter_values = filter_form.cleaned_data

    all_recommendations = matching_service.recommendations_for_ngo(
        ngo_profile,
        exclude_post_ids=requested_post_ids,
    )
    recommendations = _filter_recommendations(
        all_recommendations,
        filter_values,
        matching_service.now,
    )
    recommendation_page = Paginator(recommendations, 12).get_page(
        request.GET.get("recommendation_page")
    )
    recommended_post_ids = {
        item.food_post.pk for item in all_recommendations
    }
    other_posts = matcher.get_priority_posts().exclude(
        pk__in=recommended_post_ids
    ).select_related("donor")
    other_posts_page = Paginator(other_posts, 12).get_page(
        request.GET.get("other_page")
    )
    pagination_query = request.GET.copy()
    pagination_query.pop("recommendation_page", None)
    pagination_query.pop("other_page", None)
    matching_errors = matching_service.profile_readiness_errors(ngo_profile)

    context = {
        "posts": other_posts_page.object_list,
        "other_posts_page": other_posts_page,
        "recommendations": recommendation_page.object_list,
        "recommendation_page": recommendation_page,
        "recommendation_count": len(all_recommendations),
        "recommendation_filter_form": filter_form,
        "matching_profile_ready": not matching_errors,
        "matching_profile_errors": matching_errors,
        "matching_max_distance_km": settings.NGO_MATCHING_MAX_DISTANCE_KM,
        "pagination_query": pagination_query.urlencode(),
        "recommendation_map_url": f"{reverse('food_map')}?recommended=1",
        "expiring": expiring,
        "expiring_count": expiring.count(),
        "requested_post_ids": requested_post_ids,
        # Backward compatibility keys
        "priority_posts": other_posts_page.object_list,
        "expiring_soon": expiring,
    }
    return render(request, "ngo/dashboard.html", context)


@login_required
def request_food(request, pk):
    denied = _require_role(request, [CustomUser.RoleChoices.NGO])
    if denied:
        return denied

    food_post = get_object_or_404(FoodPost, pk=pk)
    if food_post.is_expired():
        messages.error(request, "This food post is already expired.")
        return redirect("ngo_dashboard")

    if food_post.status != FoodPost.StatusChoices.AVAILABLE:
        messages.error(request, "This food post is not available for requests.")
        return redirect("ngo_dashboard")

    already_requested = FoodRequest.objects.filter(
        ngo=request.user,
        food_post=food_post,
    ).exists()
    if already_requested:
        messages.warning(request, "You already requested this food post.")
        return redirect("ngo_dashboard")

    if request.method == "POST":
        message = request.POST.get("message", "")
        try:
            with transaction.atomic():
                locked_post = FoodPost.objects.select_for_update().get(pk=pk)
                if (
                    locked_post.status != FoodPost.StatusChoices.AVAILABLE
                    or locked_post.expiry_time <= timezone.now()
                ):
                    messages.error(
                        request,
                        "This food post is no longer available for requests.",
                    )
                    return redirect("ngo_dashboard")
                _, created = FoodRequest.objects.get_or_create(
                    ngo=request.user,
                    food_post=locked_post,
                    defaults={"message": message},
                )
        except IntegrityError:
            created = False
        if not created:
            messages.warning(request, "You already requested this food post.")
            return redirect("ngo_my_requests")
        _send_notification(
            request,
            recipient=food_post.donor.email,
            subject="New Food Request Received",
            message=f"{request.user.full_name} requested your post '{food_post.title}'.",
            method="email",
        )
        messages.success(request, "Food request submitted.")
        return redirect("ngo_my_requests")

    return render(
        request,
        "ngo/request_confirm.html",
        {"post": food_post, "food_post": food_post},
    )


@login_required
def ngo_my_requests(request):
    denied = _require_role(request, [CustomUser.RoleChoices.NGO])
    if denied:
        return denied

    requests_qs = FoodRequest.objects.filter(ngo=request.user).select_related(
        "food_post",
        "food_post__donor",
    )
    return render(
        request,
        "ngo/my_requests.html",
        {"my_requests": requests_qs, "requests": requests_qs},
    )


# VOLUNTEER
@login_required
def volunteer_dashboard(request):
    denied = _require_role(request, [CustomUser.RoleChoices.VOLUNTEER])
    if denied:
        return denied

    available_deliveries = Delivery.objects.filter(
        volunteer__isnull=True,
        is_confirmed=False,
        status=Delivery.StatusChoices.PENDING,
        food_request__status=FoodRequest.StatusChoices.APPROVED,
        food_request__food_post__status=FoodPost.StatusChoices.CLAIMED,
        food_request__food_post__expiry_time__gt=timezone.now(),
    ).select_related("food_request", "food_request__food_post", "food_request__ngo")
    my_deliveries = Delivery.objects.filter(volunteer=request.user).select_related(
        "food_request",
        "food_request__food_post",
        "food_request__ngo",
    )
    volunteer_profile, _ = VolunteerProfile.objects.get_or_create(user=request.user)

    available_count = available_deliveries.count()
    my_count = my_deliveries.count()
    return render(
        request,
        "volunteer/dashboard.html",
        {
            "available_deliveries": available_deliveries,
            "my_deliveries": my_deliveries,
            "available_count": available_count,
            "my_count": my_count,
            "volunteer_trust_score": volunteer_profile.trust_score,
        },
    )


@login_required
def accept_delivery(request, pk):
    denied = _require_role(request, [CustomUser.RoleChoices.VOLUNTEER])
    if denied:
        return denied
    if request.method != 'POST':
        return redirect('volunteer_dashboard')

    delivery = get_object_or_404(Delivery, pk=pk)
    try:
        delivery.assign_to_volunteer(request.user)
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
        return redirect("volunteer_dashboard")

    _send_notification(
        request,
        recipient=(
            delivery.food_request.food_post.donor.email
        ),
        subject='Volunteer assigned for your delivery',
        message=(
            f'Hello '
            f'{delivery.food_request.food_post.donor.full_name}'
            f',\n\n'
            f'{request.user.full_name} has accepted the '
            f'delivery for '
            f'"{delivery.food_request.food_post.title}".\n\n'
            f'They will pick up the food from your '
            f'location soon.\n\n'
            f'Your Pickup OTP: {delivery.pickup_otp}\n'
            f'Give this OTP to the volunteer when '
            f'they arrive for pickup.\n\n'
            f'- Annasetu'
        ),
        method='email'
    )

    messages.success(
        request,
        f'Delivery accepted! '
        f'Pickup from: '
        f'{delivery.food_request.food_post.location}'
    )
    return redirect('volunteer_dashboard')


@login_required
def confirm_pickup(request, pk):
    """
    Step 1 of 2.
    Volunteer enters Donor's pickup_otp to confirm
    that food has been picked up from the donor.
    """
    denied = _require_role(request, [CustomUser.RoleChoices.VOLUNTEER])
    if denied:
        return denied
    if request.method != 'POST':
        return redirect('volunteer_dashboard')

    delivery = get_object_or_404(
        Delivery,
        pk=pk,
        volunteer=request.user,
        pickup_confirmed=False
    )

    entered_otp = request.POST.get('otp', '').strip()
    if not entered_otp:
        messages.error(request, 'Please enter the OTP.')
        return redirect('volunteer_dashboard')

    result = delivery.confirm_pickup(entered_otp)

    if result == "success":
        # Notify NGO that food is on the way
        # Also send them the delivery OTP
        _send_notification(
            request,
            recipient=delivery.food_request.ngo.email,
            subject='Food is on the way!',
            message=(
                f'Hello '
                f'{delivery.food_request.ngo.full_name}'
                f',\n\n'
                f'{request.user.full_name} has picked up '
                f'"{delivery.food_request.food_post.title}"'
                f' and is on the way to you.\n\n'
                f'Your Delivery OTP: '
                f'{delivery.delivery_otp}\n\n'
                f'When the volunteer arrives, '
                f'give them this OTP to confirm '
                f'the delivery.\n\n'
                f'- Annasetu'
            ),
            method='email'
        )
        messages.success(
            request,
            'Pickup confirmed! '
            'The NGO has been notified that '
            'food is on the way.'
        )
    elif result == "expired_otp":
        messages.error(
            request,
            "Pickup OTP expired. The code cannot be reused; contact an administrator.",
        )
    elif result == "wrong_otp":
        messages.error(
            request,
            'Incorrect Pickup OTP. '
            'Please get the correct OTP from the donor.'
        )
    else:
        messages.error(request, "Pickup can no longer be confirmed for this delivery.")

    return redirect('volunteer_dashboard')


@login_required
def confirm_delivery(request, pk):
    """
    Step 2 of 2.
    Volunteer enters NGO's delivery_otp to confirm
    that food has been delivered to the NGO.
    Pickup must be confirmed first.
    """
    denied = _require_role(request, [CustomUser.RoleChoices.VOLUNTEER])
    if denied:
        return denied
    if request.method != 'POST':
        return redirect('volunteer_dashboard')

    delivery = get_object_or_404(
        Delivery,
        pk=pk,
        volunteer=request.user,
        delivery_confirmed=False
    )

    entered_otp = request.POST.get('otp', '').strip()
    if not entered_otp:
        messages.error(request, 'Please enter the OTP.')
        return redirect('volunteer_dashboard')

    result = delivery.confirm_delivery(entered_otp)
    volunteer_profile, _ = VolunteerProfile.objects.get_or_create(user=request.user)

    if result == 'pickup_first':
        messages.error(
            request,
            'You must confirm pickup first '
            'before confirming delivery.'
        )

    elif result == 'success':
        volunteer_profile.increase_score()
        # Update donor trust score
        try:
            profile = DonorProfile.objects.get(
                user=delivery.food_request.food_post.donor
            )
            profile.increase_score()
        except DonorProfile.DoesNotExist:
            pass

        # Notify donor
        _send_notification(
            request,
            recipient=(
                delivery.food_request.food_post.donor.email
            ),
            subject='Delivery completed!',
            message=(
                f'Hello '
                f'{delivery.food_request.food_post.donor.full_name}'
                f',\n\n'
                f'"{delivery.food_request.food_post.title}"'
                f' has been successfully delivered to '
                f'{delivery.food_request.ngo.full_name}.'
                f'\n\nYour trust score has been '
                f'increased by 5 points. Thank you!\n\n'
                f'- Annasetu'
            ),
            method='email'
        )

        messages.success(
            request,
            'Delivery fully confirmed! '
            'Food has reached the NGO.'
        )

    elif result == "expired_otp":
        messages.error(
            request,
            "Delivery OTP expired. The code cannot be reused; contact an administrator.",
        )
    elif result == "wrong_otp":
        volunteer_profile.decrease_score()
        messages.error(
            request,
            'Incorrect Delivery OTP. '
            'Please get the correct OTP from the NGO.'
        )
    else:
        messages.error(request, "Delivery can no longer be confirmed.")

    return redirect('volunteer_dashboard')


# ADMIN
@login_required
def admin_dashboard(request):
    denied = _require_role(request, [CustomUser.RoleChoices.ADMIN])
    if denied:
        return denied

    matcher = FoodMatcher()
    stats = matcher.get_stats()

    total_users = CustomUser.objects.count()
    donor_count = CustomUser.objects.filter(role=CustomUser.RoleChoices.DONOR).count()
    ngo_count = CustomUser.objects.filter(role=CustomUser.RoleChoices.NGO).count()
    volunteer_count = CustomUser.objects.filter(
        role=CustomUser.RoleChoices.VOLUNTEER
    ).count()
    admin_count = CustomUser.objects.filter(role=CustomUser.RoleChoices.ADMIN).count()

    def _percentage(value):
        return round((value / total_users) * 100, 2) if total_users else 0

    user_counts = {
        "total": total_users,
        "donor": {"count": donor_count, "percentage": _percentage(donor_count)},
        "ngo": {"count": ngo_count, "percentage": _percentage(ngo_count)},
        "volunteer": {
            "count": volunteer_count,
            "percentage": _percentage(volunteer_count),
        },
        "admin": {"count": admin_count, "percentage": _percentage(admin_count)},
    }

    recent_posts = FoodPost.objects.select_related("donor").order_by("-created_at")[:10]
    expiring_posts = FoodPost.objects.filter(
        status=FoodPost.StatusChoices.AVAILABLE,
        expiry_time__lte=timezone.now() + timedelta(hours=6),
    ).order_by("expiry_time")
    recent_requests = FoodRequest.objects.select_related("ngo", "food_post").order_by(
        "-requested_at"
    )[:8]
    pending_request_count = FoodRequest.objects.filter(
        status=FoodRequest.StatusChoices.PENDING
    ).count()
    delivery_stats = {
        "total": Delivery.objects.count(),
        "pending": Delivery.objects.filter(status=Delivery.StatusChoices.PENDING).count(),
        "picked_up": Delivery.objects.filter(
            status=Delivery.StatusChoices.PICKED_UP
        ).count(),
        "delivered": Delivery.objects.filter(
            status=Delivery.StatusChoices.DELIVERED
        ).count(),
        "confirmed": Delivery.objects.filter(is_confirmed=True).count(),
    }

    context = {
        "stats": stats,
        "user_counts": user_counts,
        "recent_posts": recent_posts,
        "expiring_posts": expiring_posts,
        "recent_requests": recent_requests,
        "pending_request_count": pending_request_count,
        "delivery_stats": delivery_stats,
        # Phase 9 explicit context
        "total_users": total_users,
        "donor_count": donor_count,
        "ngo_count": ngo_count,
        "volunteer_count": volunteer_count,
        "donor_percent": user_counts["donor"]["percentage"],
        "ngo_percent": user_counts["ngo"]["percentage"],
        "volunteer_percent": user_counts["volunteer"]["percentage"],
        "completed_deliveries": delivery_stats["confirmed"],
        "total_deliveries": delivery_stats["total"],
    }
    return render(request, "admin_panel/dashboard.html", context)


@login_required
def admin_expire_food(request):
    denied = _require_role(request, [CustomUser.RoleChoices.ADMIN])
    if denied:
        return denied

    if request.method != "POST":
        messages.error(request, "Invalid request method.")
        return redirect("admin_dashboard")

    expired_count = FoodMatcher().auto_expire_old_posts()
    messages.info(request, f"{expired_count} posts marked as expired.")
    return redirect("admin_dashboard")


# ERROR PAGES
def custom_404(request, exception):
    return render(request, "404.html", status=404)


def custom_403(request, exception):
    return render(request, "403.html", status=403)
