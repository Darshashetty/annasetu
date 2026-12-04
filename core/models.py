import secrets
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone

from .validators import validate_image_upload_size


def generate_otp():
    return f"{secrets.randbelow(900000) + 100000:06d}"


class CustomUserManager(BaseUserManager):
    # OOP: Encapsulation - create_user and create_superuser logic is encapsulated in manager methods.
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email must be provided.")
        if not password:
            raise ValueError("Password must be provided.")

        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("role", CustomUser.RoleChoices.ADMIN)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self.create_user(email, password, **extra_fields)


class CustomUser(AbstractBaseUser, PermissionsMixin):
    # OOP: Inheritance - CustomUser inherits authentication and permissions behavior.
    class RoleChoices(models.TextChoices):
        DONOR = "donor", "Donor"
        NGO = "ngo", "NGO"
        VOLUNTEER = "volunteer", "Volunteer"
        ADMIN = "admin", "Admin"

    email = models.EmailField(unique=True)
    phone_number = models.CharField(max_length=20, unique=True, null=True, blank=True)
    full_name = models.CharField(max_length=255)
    role = models.CharField(max_length=20, choices=RoleChoices.choices)
    profile_pic = models.ImageField(
        upload_to="profiles/",
        null=True,
        blank=True,
        validators=[validate_image_upload_size],
    )
    email_verified = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = CustomUserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name", "role"]

    def __str__(self):
        return f"{self.full_name} ({self.email})"

    def get_dashboard_url(self):
        # OOP: Polymorphism - same interface, different role-based behavior.
        role_urls = {
            self.RoleChoices.DONOR: "/donor/",
            self.RoleChoices.NGO: "/ngo/",
            self.RoleChoices.VOLUNTEER: "/volunteer/",
            self.RoleChoices.ADMIN: "/admin-panel/",
        }
        return role_urls.get(self.role, "/dashboard/")


class DonorProfile(models.Model):
    # OOP: Encapsulation - donor score behavior and validation rules are encapsulated in methods.
    user = models.OneToOneField(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="donor_profile",
    )
    trust_score = models.IntegerField(default=0)

    def __str__(self):
        return f"DonorProfile<{self.user.email}>"

    def update_trust_score(self, delta):
        self.trust_score = max(0, self.trust_score + delta)
        self.save(update_fields=["trust_score"])

    def increase_score(self):
        self.update_trust_score(+5)

    def decrease_score(self):
        self.update_trust_score(-2)

    def get_score_label(self):
        if self.trust_score >= 85:
            return "Excellent"
        if self.trust_score >= 70:
            return "Good"
        if self.trust_score >= 50:
            return "Average"
        return "Needs Improvement"


class NGOProfile(models.Model):
    user = models.OneToOneField(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="ngo_profile",
    )
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    supported_categories = models.JSONField(default=list, blank=True)
    max_quantity_per_donation = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
    )
    preferred_quantity_per_donation = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
    )
    pickup_lead_time_minutes = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(1440)],
    )
    accepting_donations = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["accepting_donations", "max_quantity_per_donation"],
                name="ngo_accepting_capacity_idx",
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(latitude__isnull=True, longitude__isnull=True)
                    | Q(latitude__isnull=False, longitude__isnull=False)
                ),
                name="ngo_profile_coordinates_paired",
            ),
            models.CheckConstraint(
                condition=(
                    Q(latitude__isnull=True)
                    | Q(latitude__gte=-90, latitude__lte=90)
                ),
                name="ngo_profile_latitude_range",
            ),
            models.CheckConstraint(
                condition=(
                    Q(longitude__isnull=True)
                    | Q(longitude__gte=-180, longitude__lte=180)
                ),
                name="ngo_profile_longitude_range",
            ),
            models.CheckConstraint(
                condition=(
                    Q(max_quantity_per_donation__isnull=True)
                    | Q(max_quantity_per_donation__gt=0)
                ),
                name="ngo_profile_capacity_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(preferred_quantity_per_donation__isnull=True)
                    | Q(preferred_quantity_per_donation__gt=0)
                ),
                name="ngo_profile_preferred_qty_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(preferred_quantity_per_donation__isnull=True)
                    | Q(max_quantity_per_donation__isnull=True)
                    | Q(preferred_quantity_per_donation__lte=F("max_quantity_per_donation"))
                ),
                name="ngo_profile_preferred_within_capacity",
            ),
            models.CheckConstraint(
                condition=(
                    Q(pickup_lead_time_minutes__isnull=True)
                    | Q(
                        pickup_lead_time_minutes__gte=1,
                        pickup_lead_time_minutes__lte=1440,
                    )
                ),
                name="ngo_profile_lead_time_range",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if (self.latitude is None) != (self.longitude is None):
            errors["longitude"] = "Enter both coordinates or leave both blank."

        valid_categories = {value for value, _ in FoodPost.CategoryChoices.choices}
        if not isinstance(self.supported_categories, list) or any(
            category not in valid_categories
            for category in self.supported_categories
        ):
            errors["supported_categories"] = "Choose valid food categories."

        if self.accepting_donations:
            if not self.supported_categories:
                errors["supported_categories"] = (
                    "Select at least one category before accepting donations."
                )
            if self.latitude is None or self.longitude is None:
                errors["latitude"] = (
                    "Add your location before accepting donation recommendations."
                )
            if self.max_quantity_per_donation is None:
                errors["max_quantity_per_donation"] = (
                    "Add your maximum quantity before accepting donations."
                )
            if self.preferred_quantity_per_donation is None:
                errors["preferred_quantity_per_donation"] = (
                    "Add your preferred quantity before accepting donations."
                )
            if self.pickup_lead_time_minutes is None:
                errors["pickup_lead_time_minutes"] = (
                    "Add a typical pickup lead time before accepting donations."
                )

        if (
            self.preferred_quantity_per_donation is not None
            and self.max_quantity_per_donation is not None
            and self.preferred_quantity_per_donation > self.max_quantity_per_donation
        ):
            errors["preferred_quantity_per_donation"] = (
                "Preferred quantity cannot exceed maximum capacity."
            )

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"NGOProfile<{self.user.email}>"


class VolunteerProfile(models.Model):
    # OOP: Encapsulation - volunteer trust score behavior is encapsulated in model methods.
    user = models.OneToOneField(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="volunteer_profile",
    )
    trust_score = models.IntegerField(default=0)

    def __str__(self):
        return f"VolunteerProfile<{self.user.email}>"

    def update_trust_score(self, delta):
        self.trust_score = max(0, self.trust_score + delta)
        self.save(update_fields=["trust_score"])

    def increase_score(self):
        self.update_trust_score(+5)

    def decrease_score(self):
        self.update_trust_score(-2)

    def get_score_label(self):
        if self.trust_score >= 85:
            return "Excellent"
        if self.trust_score >= 70:
            return "Good"
        if self.trust_score >= 50:
            return "Average"
        return "Needs Improvement"


class FoodPost(models.Model):
    # OOP: Encapsulation - post state transitions and checks are wrapped inside model methods.
    class CategoryChoices(models.TextChoices):
        COOKED = "cooked", "Cooked"
        RAW = "raw", "Raw"
        PACKAGED = "packaged", "Packaged"
        BAKERY = "bakery", "Bakery"

    class StatusChoices(models.TextChoices):
        AVAILABLE = "available", "Available"
        CLAIMED = "claimed", "Claimed"
        DELIVERED = "delivered", "Delivered"
        EXPIRED = "expired", "Expired"

    donor = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="food_posts",
    )
    title = models.CharField(max_length=255)
    description = models.TextField()
    quantity = models.PositiveIntegerField()
    weight_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Optional recorded donation weight in kilograms.",
    )
    category = models.CharField(max_length=20, choices=CategoryChoices.choices)
    image = models.ImageField(
        upload_to="food_posts/",
        validators=[validate_image_upload_size],
    )
    location = models.CharField(max_length=255)
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
    )
    expiry_time = models.DateTimeField()
    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.AVAILABLE,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["expiry_time"]
        indexes = [
            models.Index(fields=["status", "expiry_time"], name="food_status_expiry_idx"),
            models.Index(
                fields=["status", "category", "expiry_time"],
                name="food_status_category_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(weight_kg__isnull=True) | Q(weight_kg__gt=0),
                name="foodpost_weight_kg_positive_or_null",
            )
        ]

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"

    def is_expired(self):
        return timezone.now() >= self.expiry_time

    def mark_claimed(self):
        self.status = self.StatusChoices.CLAIMED
        self.save(update_fields=["status"])

    def mark_delivered(self):
        self.status = self.StatusChoices.DELIVERED
        self.save(update_fields=["status"])

    def time_remaining(self):
        remaining = self.expiry_time - timezone.now()
        if remaining.total_seconds() <= 0:
            return timedelta(seconds=0)
        return remaining

    def has_map(self):
        return self.latitude is not None and self.longitude is not None


class FoodRequest(models.Model):
    class StatusChoices(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        COMPLETED = "completed", "Completed"

    ngo = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="food_requests",
    )
    food_post = models.ForeignKey(
        FoodPost,
        on_delete=models.CASCADE,
        related_name="requests",
    )
    message = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.PENDING,
    )
    requested_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("ngo", "food_post")
        indexes = [
            models.Index(
                fields=["food_post", "status"],
                name="foodreq_post_status_idx",
            )
        ]

    def __str__(self):
        return f"FoodRequest<{self.ngo.email} -> {self.food_post.title}>"

    @transaction.atomic
    def approve(self):
        locked_request = (
            FoodRequest.objects.select_for_update()
            .select_related("food_post")
            .get(pk=self.pk)
        )
        post = FoodPost.objects.select_for_update().get(
            pk=locked_request.food_post_id
        )
        if locked_request.status != self.StatusChoices.PENDING:
            raise ValidationError("Only a pending request can be approved.")
        now = timezone.now()
        if post.status != FoodPost.StatusChoices.AVAILABLE or post.expiry_time <= now:
            raise ValidationError("Only an available, unexpired post can be approved.")

        claimed = FoodPost.objects.filter(
            pk=post.pk,
            status=FoodPost.StatusChoices.AVAILABLE,
            expiry_time__gt=now,
        ).update(status=FoodPost.StatusChoices.CLAIMED)
        if claimed != 1:
            raise ValidationError("This food post is no longer available.")

        locked_request.status = self.StatusChoices.APPROVED
        locked_request.save(update_fields=["status"])
        delivery, _ = Delivery.objects.get_or_create(
            food_request=locked_request,
            defaults={
                "pickup_otp": generate_otp(),
                "delivery_otp": generate_otp(),
            }
        )
        self.refresh_from_db()
        return delivery

    def reject(self):
        if self.status != self.StatusChoices.PENDING:
            raise ValidationError("Only a pending request can be rejected.")
        self.status = self.StatusChoices.REJECTED
        self.save(update_fields=["status"])


class Delivery(models.Model):
    class StatusChoices(models.TextChoices):
        PENDING = "pending", "Pending"
        PICKED_UP = "picked_up", "Picked Up"
        DELIVERED = "delivered", "Delivered"

    STATUS_CHOICES = StatusChoices.choices

    food_request = models.OneToOneField(
        FoodRequest,
        on_delete=models.CASCADE,
        related_name='delivery'
    )
    volunteer = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='deliveries'
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=StatusChoices.PENDING,
    )

    # OTP validity begins when a volunteer accepts the delivery, not approval.
    volunteer_assigned_at = models.DateTimeField(null=True, blank=True)

    # Donor gives this OTP to Volunteer at pickup
    pickup_otp       = models.CharField(max_length=6, default=generate_otp)
    pickup_confirmed = models.BooleanField(default=False)
    picked_up_at     = models.DateTimeField(
        null=True, blank=True)

    # NGO gives this OTP to Volunteer at delivery
    delivery_otp       = models.CharField(max_length=6, default=generate_otp)
    delivery_confirmed = models.BooleanField(default=False)
    delivered_at       = models.DateTimeField(
        null=True, blank=True)

    is_confirmed = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)

    # OOP: Encapsulation - pickup logic inside class
    @property
    def pickup_otp_expires_at(self):
        if self.volunteer_assigned_at is None:
            return None
        return self.volunteer_assigned_at + timedelta(hours=24)

    @property
    def delivery_otp_expires_at(self):
        if self.picked_up_at is None:
            return None
        return self.picked_up_at + timedelta(hours=12)

    def pickup_otp_is_expired(self, at=None):
        expires_at = self.pickup_otp_expires_at
        return expires_at is None or (at or timezone.now()) >= expires_at

    def delivery_otp_is_expired(self, at=None):
        expires_at = self.delivery_otp_expires_at
        return expires_at is None or (at or timezone.now()) >= expires_at

    @transaction.atomic
    def assign_to_volunteer(self, volunteer, assigned_at=None):
        if volunteer.role != CustomUser.RoleChoices.VOLUNTEER:
            raise ValidationError("Only a volunteer can accept a delivery.")
        delivery = (
            Delivery.objects.select_for_update()
            .select_related("food_request__food_post")
            .get(pk=self.pk)
        )
        if (
            delivery.volunteer_id is not None
            or delivery.is_confirmed
            or delivery.pickup_confirmed
            or delivery.status != self.StatusChoices.PENDING
        ):
            raise ValidationError("This delivery is no longer available.")
        post = delivery.food_request.food_post
        if post.is_expired() or post.status != FoodPost.StatusChoices.CLAIMED:
            raise ValidationError("This delivery is no longer available.")

        delivery.volunteer = volunteer
        delivery.volunteer_assigned_at = assigned_at or timezone.now()
        delivery.save(update_fields=["volunteer", "volunteer_assigned_at"])
        self.refresh_from_db()
        return self

    @transaction.atomic
    def confirm_pickup(self, entered_otp, at=None):
        delivery = Delivery.objects.select_for_update().get(pk=self.pk)
        now = at or timezone.now()
        if (
            delivery.volunteer_id is None
            or delivery.volunteer_assigned_at is None
            or delivery.pickup_confirmed
            or delivery.is_confirmed
            or delivery.status != self.StatusChoices.PENDING
        ):
            return "invalid_transition"
        if delivery.pickup_otp_is_expired(now):
            return "expired_otp"
        if not secrets.compare_digest(str(delivery.pickup_otp), str(entered_otp)):
            return "wrong_otp"

        delivery.pickup_confirmed = True
        delivery.status = self.StatusChoices.PICKED_UP
        delivery.picked_up_at = now
        delivery.save(
            update_fields=["pickup_confirmed", "status", "picked_up_at"]
        )
        self.refresh_from_db()
        return "success"

    # OOP: Encapsulation - delivery logic inside class
    @transaction.atomic
    def confirm_delivery(self, entered_otp, at=None):
        delivery = (
            Delivery.objects.select_for_update()
            .select_related("food_request__food_post")
            .get(pk=self.pk)
        )
        if not delivery.pickup_confirmed:
            return "pickup_first"
        if (
            delivery.volunteer_id is None
            or delivery.delivery_confirmed
            or delivery.is_confirmed
            or delivery.status != self.StatusChoices.PICKED_UP
        ):
            return "invalid_transition"
        now = at or timezone.now()
        if delivery.delivery_otp_is_expired(now):
            return "expired_otp"
        if not secrets.compare_digest(str(delivery.delivery_otp), str(entered_otp)):
            return "wrong_otp"

        delivery.delivery_confirmed = True
        delivery.is_confirmed = True
        delivery.status = self.StatusChoices.DELIVERED
        delivery.delivered_at = now
        food_request = delivery.food_request
        food_request.status = FoodRequest.StatusChoices.COMPLETED
        food_request.food_post.status = FoodPost.StatusChoices.DELIVERED
        food_request.food_post.save(update_fields=["status"])
        food_request.save(update_fields=["status"])
        delivery.save(
            update_fields=[
                "delivery_confirmed",
                "is_confirmed",
                "status",
                "delivered_at",
            ]
        )
        self.refresh_from_db()
        return "success"

    @property
    def otp(self):
        # Backward compatibility: legacy views/templates may still reference `delivery.otp`.
        return self.delivery_otp

    def __str__(self):
        return (f'Delivery - '
                f'{self.food_request.food_post.title} '
                f'| Pickup OTP: {self.pickup_otp}')

    class Meta:
        ordering = ['-created_at']


class Rating(models.Model):
    rater = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="ratings_given",
    )
    rated_user = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="ratings_received",
    )
    delivery = models.ForeignKey(
        Delivery,
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    score = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Rating<{self.score}/5>"


# OOP CONCEPTS: Encapsulation(CustomUserManager, DonorProfile, VolunteerProfile, FoodPost, Delivery), Inheritance(CustomUser<-AbstractBaseUser), Polymorphism(get_dashboard_url), Abstraction(notification.py)
