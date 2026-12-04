import math
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import CustomUser, FoodPost, NGOProfile

EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True)
class FoodRecommendation:
    food_post: FoodPost
    distance_km: float
    estimated_pickup_minutes: float
    matching_score: float
    match_explanation: str


@dataclass(frozen=True)
class NGORecommendation:
    ngo_profile: NGOProfile
    distance_km: float
    estimated_pickup_minutes: float
    matching_score: float
    match_explanation: str


def _validated_coordinates(latitude, longitude):
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError, OverflowError):
        return None
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None
    return latitude, longitude


def haversine_distance_km(latitude_a, longitude_a, latitude_b, longitude_b):
    coordinates_a = _validated_coordinates(latitude_a, longitude_a)
    coordinates_b = _validated_coordinates(latitude_b, longitude_b)
    if coordinates_a is None or coordinates_b is None:
        return None

    latitude_a, longitude_a = map(math.radians, coordinates_a)
    latitude_b, longitude_b = map(math.radians, coordinates_b)
    latitude_delta = latitude_b - latitude_a
    longitude_delta = longitude_b - longitude_a
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(latitude_a)
        * math.cos(latitude_b)
        * math.sin(longitude_delta / 2) ** 2
    )
    haversine = min(1.0, max(0.0, haversine))
    return EARTH_RADIUS_KM * 2 * math.atan2(
        math.sqrt(haversine),
        math.sqrt(1 - haversine),
    )


class NGOMatchingService:
    def __init__(self, now=None):
        self.now = now or timezone.now()
        self.weights = settings.NGO_MATCHING_WEIGHTS
        self.max_distance_km = settings.NGO_MATCHING_MAX_DISTANCE_KM
        self.travel_speed_kmh = settings.NGO_MATCHING_TRAVEL_SPEED_KMH
        self.pickup_buffer_minutes = settings.NGO_MATCHING_PICKUP_BUFFER_MINUTES
        self.expiry_urgency_hours = settings.NGO_MATCHING_EXPIRY_URGENCY_HOURS

    @staticmethod
    def _profile_data(profile):
        if (
            profile is None
            or profile.user.role != CustomUser.RoleChoices.NGO
            or not profile.user.is_active
            or not profile.user.email_verified
            or not profile.accepting_donations
        ):
            return None

        valid_categories = {value for value, _ in FoodPost.CategoryChoices.choices}
        categories = profile.supported_categories
        coordinates = _validated_coordinates(profile.latitude, profile.longitude)
        capacity = profile.max_quantity_per_donation
        preferred_quantity = profile.preferred_quantity_per_donation
        lead_time = profile.pickup_lead_time_minutes

        if (
            not isinstance(categories, list)
            or not categories
            or any(category not in valid_categories for category in categories)
            or coordinates is None
            or not isinstance(capacity, int)
            or isinstance(capacity, bool)
            or capacity < 1
            or not isinstance(preferred_quantity, int)
            or isinstance(preferred_quantity, bool)
            or not 1 <= preferred_quantity <= capacity
            or not isinstance(lead_time, int)
            or isinstance(lead_time, bool)
            or not 1 <= lead_time <= 1440
        ):
            return None

        return {
            "coordinates": coordinates,
            "categories": frozenset(categories),
            "capacity": capacity,
            "preferred_quantity": preferred_quantity,
            "lead_time": lead_time,
        }

    def profile_readiness_errors(self, profile):
        if profile is None:
            return ["Complete your NGO matching profile."]
        errors = []
        if not profile.accepting_donations:
            errors.append("Enable accepting donation recommendations.")
        if _validated_coordinates(profile.latitude, profile.longitude) is None:
            errors.append("Add a valid NGO location.")
        valid_categories = {value for value, _ in FoodPost.CategoryChoices.choices}
        categories = profile.supported_categories
        if (
            not isinstance(categories, list)
            or not categories
            or any(category not in valid_categories for category in categories)
        ):
            errors.append("Select at least one supported food category.")
        capacity = profile.max_quantity_per_donation
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            errors.append("Set your maximum quantity per donation.")
        preferred = profile.preferred_quantity_per_donation
        if (
            not isinstance(preferred, int)
            or isinstance(preferred, bool)
            or preferred < 1
            or (isinstance(capacity, int) and preferred > capacity)
        ):
            errors.append("Set a preferred quantity no greater than your capacity.")
        lead_time = profile.pickup_lead_time_minutes
        if (
            not isinstance(lead_time, int)
            or isinstance(lead_time, bool)
            or not 1 <= lead_time <= 1440
        ):
            errors.append("Set your typical pickup preparation time.")
        return errors

    def _distance_bounds(self, latitude, longitude, distance_limit):
        latitude_delta = math.degrees(distance_limit / EARTH_RADIUS_KM)
        minimum_latitude = max(-90, latitude - latitude_delta)
        maximum_latitude = min(90, latitude + latitude_delta)
        maximum_absolute_latitude = max(
            abs(minimum_latitude),
            abs(maximum_latitude),
        )
        cosine = math.cos(math.radians(maximum_absolute_latitude))
        if cosine <= 0:
            longitude_delta = 180
        else:
            longitude_delta = min(
                180,
                math.degrees(distance_limit / (EARTH_RADIUS_KM * cosine)),
            )
        minimum_longitude = longitude - longitude_delta
        maximum_longitude = longitude + longitude_delta
        return (
            minimum_latitude,
            maximum_latitude,
            minimum_longitude,
            maximum_longitude,
        )

    def _candidate_posts(self, profile_data, filters=None, exclude_post_ids=()):
        latitude, longitude = profile_data["coordinates"]
        distance_limit = self.max_distance_km
        if filters and filters.get("max_distance_km") is not None:
            distance_limit = min(
                distance_limit,
                float(filters["max_distance_km"]),
            )
        (
            minimum_latitude,
            maximum_latitude,
            minimum_longitude,
            maximum_longitude,
        ) = self._distance_bounds(latitude, longitude, distance_limit)

        queryset = FoodPost.objects.filter(
            status=FoodPost.StatusChoices.AVAILABLE,
            expiry_time__gt=self.now,
            quantity__gt=0,
            quantity__lte=profile_data["capacity"],
            category__in=profile_data["categories"],
            latitude__gte=-90,
            latitude__lte=90,
            longitude__gte=-180,
            longitude__lte=180,
            latitude__range=(minimum_latitude, maximum_latitude),
        ).filter(
            Q(
                longitude__gte=minimum_longitude,
                longitude__lte=maximum_longitude,
            )
            if -180 <= minimum_longitude and maximum_longitude <= 180
            else (
                Q(longitude__gte=minimum_longitude)
                | Q(longitude__lte=maximum_longitude)
            )
        )

        if minimum_longitude < -180:
            queryset = queryset.filter(
                Q(longitude__gte=minimum_longitude + 360)
                | Q(longitude__lte=maximum_longitude)
            )
        elif maximum_longitude > 180:
            queryset = queryset.filter(
                Q(longitude__gte=minimum_longitude)
                | Q(longitude__lte=maximum_longitude - 360)
            )

        if exclude_post_ids:
            queryset = queryset.exclude(pk__in=exclude_post_ids)
        if filters:
            if filters.get("category"):
                queryset = queryset.filter(category=filters["category"])
            if filters.get("quantity_min") is not None:
                queryset = queryset.filter(quantity__gte=filters["quantity_min"])
            if filters.get("quantity_max") is not None:
                queryset = queryset.filter(quantity__lte=filters["quantity_max"])
            if filters.get("expiry_within_hours"):
                cutoff = self.now + timedelta(
                    hours=int(filters["expiry_within_hours"])
                )
                queryset = queryset.filter(expiry_time__lte=cutoff)

        return queryset.select_related("donor").order_by("expiry_time", "pk")

    def _evaluate(self, food_post, profile, profile_data, distance_limit=None):
        if (
            food_post.status != FoodPost.StatusChoices.AVAILABLE
            or food_post.expiry_time <= self.now
            or food_post.quantity <= 0
            or food_post.quantity > profile_data["capacity"]
            or food_post.category not in profile_data["categories"]
        ):
            return None

        food_coordinates = _validated_coordinates(
            food_post.latitude,
            food_post.longitude,
        )
        if food_coordinates is None:
            return None
        distance_km = haversine_distance_km(
            profile_data["coordinates"][0],
            profile_data["coordinates"][1],
            food_coordinates[0],
            food_coordinates[1],
        )
        if distance_limit is None:
            distance_limit = self.max_distance_km
        if distance_km is None or distance_km > distance_limit:
            return None

        remaining_minutes = (food_post.expiry_time - self.now).total_seconds() / 60
        travel_minutes = distance_km / self.travel_speed_kmh * 60
        estimated_pickup_minutes = (
            profile_data["lead_time"]
            + travel_minutes
            + self.pickup_buffer_minutes
        )
        if estimated_pickup_minutes >= remaining_minutes:
            return None

        quantity_ratio = food_post.quantity / profile_data["capacity"]
        preferred_quantity = profile_data["preferred_quantity"]
        quantity_compatibility = max(
            0.0,
            1.0 - abs(food_post.quantity - preferred_quantity) / preferred_quantity,
        )
        expiry_factor = max(
            0.0,
            min(
                1.0,
                1.0
                - (remaining_minutes / 60) / self.expiry_urgency_hours,
            ),
        )
        distance_factor = max(
            0.0,
            1.0 - distance_km / self.max_distance_km,
        )
        factors = {
            "distance": distance_factor,
            "category": 1.0,
            "availability_capacity": 0.5 + 0.5 * quantity_ratio,
            "expiry_urgency": expiry_factor,
            "quantity_compatibility": quantity_compatibility,
        }
        score = sum(
            self.weights[name] * factors[name]
            for name in self.weights
        )
        category_label = food_post.get_category_display().lower()
        explanation = (
            f"Recommended because your NGO accepts {category_label}, is "
            f"{distance_km:.1f} km from the pickup, has capacity up to "
            f"{profile_data['capacity']} and prefers {preferred_quantity}, and estimated pickup "
            f"({estimated_pickup_minutes:.0f} min, including preparation, travel "
            f"at {self.travel_speed_kmh:g} km/h and a {self.pickup_buffer_minutes} "
            f"min buffer) is before expiry."
        )
        return NGORecommendation(
            ngo_profile=profile,
            distance_km=distance_km,
            estimated_pickup_minutes=estimated_pickup_minutes,
            matching_score=round(min(100.0, max(0.0, score)), 2),
            match_explanation=explanation,
        )

    def recommendations_for_ngo(
        self,
        ngo_user,
        filters=None,
        exclude_post_ids=(),
    ):
        if ngo_user is None:
            return []
        if isinstance(ngo_user, NGOProfile):
            profile = ngo_user
        else:
            try:
                profile = ngo_user.ngo_profile
            except NGOProfile.DoesNotExist:
                return []
        profile_data = self._profile_data(profile)
        if profile_data is None:
            return []

        distance_limit = self.max_distance_km
        if filters and filters.get("max_distance_km") is not None:
            distance_limit = min(
                distance_limit,
                float(filters["max_distance_km"]),
            )
        recommendations = []
        for food_post in self._candidate_posts(
            profile_data,
            filters=filters,
            exclude_post_ids=exclude_post_ids,
        ):
            match = self._evaluate(
                food_post,
                profile,
                profile_data,
                distance_limit=distance_limit,
            )
            if match is not None:
                recommendations.append(
                    FoodRecommendation(
                        food_post=food_post,
                        distance_km=match.distance_km,
                        estimated_pickup_minutes=match.estimated_pickup_minutes,
                        matching_score=match.matching_score,
                        match_explanation=match.match_explanation,
                    )
                )
        recommendations.sort(
            key=lambda recommendation: (
                recommendation.food_post.expiry_time,
                -recommendation.matching_score,
                recommendation.distance_km,
            )
        )
        return recommendations

    def recommendations_for_post(self, food_post, profiles=None):
        if profiles is None:
            profiles = NGOProfile.objects.filter(
                accepting_donations=True,
                user__role=CustomUser.RoleChoices.NGO,
                user__is_active=True,
                user__email_verified=True,
            ).select_related("user")
        recommendations = []
        for profile in profiles:
            profile_data = self._profile_data(profile)
            if profile_data is None:
                continue
            match = self._evaluate(food_post, profile, profile_data)
            if match is not None:
                recommendations.append(match)
        recommendations.sort(
            key=lambda recommendation: (
                -recommendation.matching_score,
                recommendation.distance_km,
                recommendation.ngo_profile.pk,
            )
        )
        return recommendations

    def suitable_ngo_counts(self, food_posts):
        profiles = list(
            NGOProfile.objects.filter(
                accepting_donations=True,
                user__role=CustomUser.RoleChoices.NGO,
                user__is_active=True,
                user__email_verified=True,
            ).select_related("user")
        )
        profile_data = [
            (profile, self._profile_data(profile))
            for profile in profiles
        ]
        return {
            food_post.pk: sum(
                1
                for profile, data in profile_data
                if data is not None and self._evaluate(food_post, profile, data)
            )
            for food_post in food_posts
        }


class FoodMatcher:
    # OOP: Encapsulation - private __queryset, all food logic in one class
    def __init__(self):
        self.__queryset = FoodPost.objects.filter(status=FoodPost.StatusChoices.AVAILABLE)

    def get_priority_posts(self):
        return self.__queryset.filter(
            expiry_time__gt=timezone.now()
        ).order_by("expiry_time")

    def get_expiring_soon(self, hours=6):
        now = timezone.now()
        cutoff = now + timedelta(hours=hours)
        return self.__queryset.filter(
            expiry_time__gt=now,
            expiry_time__lte=cutoff,
        )

    def get_by_category(self, category):
        return self.__queryset.filter(
            category=category,
            expiry_time__gt=timezone.now(),
        )

    def get_stats(self):
        queryset = FoodPost.objects.all()
        return {
            "total": queryset.count(),
            "available": queryset.filter(status=FoodPost.StatusChoices.AVAILABLE).count(),
            "claimed": queryset.filter(status=FoodPost.StatusChoices.CLAIMED).count(),
            "delivered": queryset.filter(status=FoodPost.StatusChoices.DELIVERED).count(),
            "expired": queryset.filter(status=FoodPost.StatusChoices.EXPIRED).count(),
        }

    def auto_expire_old_posts(self):
        now = timezone.now()
        posts = self.__queryset.filter(expiry_time__lte=now).select_related("donor")
        expired_count = 0

        with transaction.atomic():
            for post in posts:
                post.status = FoodPost.StatusChoices.EXPIRED
                post.save(update_fields=["status"])

                donor_profile = getattr(post.donor, "donor_profile", None)
                if donor_profile is not None:
                    donor_profile.decrease_score()

                expired_count += 1

        return expired_count

