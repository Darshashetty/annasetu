from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from importlib import import_module
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest import mock, skipUnless
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError, ImproperlyConfigured
from django.core import mail, signing
from django.db import close_old_connections, connection
from django.db.migrations.operations.fields import AddField
from django.db.migrations.operations.special import RunPython
from django.template.loader import render_to_string
from django.urls import reverse
from django.test import (
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile

from ahaar_bonton.settings import (
    _database_configuration,
    _ngo_matching_configuration,
    _require_postgres_outside_debug,
    _security_configuration,
)
from Food.forms import FoodPostForm
from Food.services.matching import (
    FoodMatcher,
    NGOMatchingService,
    haversine_distance_km,
)
from delivery.services.notification import notify
from users.forms import (
    CustomRegistrationForm,
    NGOProfileForm,
    NGORecommendationFilterForm,
    ProfileUpdateForm,
)
from .models import CustomUser, Delivery, FoodPost, FoodRequest, NGOProfile
from .validators import MAX_IMAGE_UPLOAD_SIZE_BYTES, validate_image_upload_size


class FoodMapTemplateTests(SimpleTestCase):
    def test_map_uses_approximate_location_and_has_filters(self):
        post = SimpleNamespace(
            latitude=Decimal("12.97"),
            longitude=Decimal("77.59"),
            title="Cooked meals",
            quantity=5,
            category="cooked",
            category_label="Cooked",
            expires_at="2099-01-01T00:00:00+00:00",
        )

        html = render_to_string("food_map.html", {"posts": [post]})

        self.assertIn("Approximate pickup area", html)
        self.assertIn('id="mapCategoryFilter"', html)
        self.assertIn('id="mapExpiryFilter"', html)
        self.assertIn('id="mapDistanceFilter"', html)
        self.assertIn("navigator.geolocation.getCurrentPosition", html)
        self.assertIn("function distanceKm", html)
        self.assertNotIn("Get directions", html)
        self.assertNotIn("donor:", html)


class ImageUploadValidationTests(SimpleTestCase):
    def test_image_upload_size_limit_accepts_boundary_and_rejects_larger_files(self):
        accepted = SimpleUploadedFile(
            "image.png",
            b"x" * MAX_IMAGE_UPLOAD_SIZE_BYTES,
            content_type="image/png",
        )
        too_large = SimpleUploadedFile(
            "image.png",
            b"x" * (MAX_IMAGE_UPLOAD_SIZE_BYTES + 1),
            content_type="image/png",
        )

        validate_image_upload_size(accepted)
        with self.assertRaises(ValidationError):
            validate_image_upload_size(too_large)
        for form in (FoodPostForm(), CustomRegistrationForm(), ProfileUpdateForm()):
            field_name = "image" if "image" in form.fields else "profile_pic"
            self.assertIn(
                validate_image_upload_size,
                form.fields[field_name].validators,
            )


class FoodLocationPrivacyTests(TestCase):
    def setUp(self):
        self.donor = CustomUser.objects.create_user(
            email="donor@example.com",
            password="test-password",
            full_name="Private Donor Name",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.ngo = CustomUser.objects.create_user(
            email="ngo@example.com",
            password="test-password",
            full_name="Community NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        self.volunteer = CustomUser.objects.create_user(
            email="volunteer@example.com",
            password="test-password",
            full_name="Volunteer",
            role=CustomUser.RoleChoices.VOLUNTEER,
        )
        self.post = FoodPost.objects.create(
            donor=self.donor,
            title="Cooked meals",
            description="Fresh meals",
            quantity=5,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="123 Private Pickup Street, Bengaluru",
            latitude=Decimal("12.971600"),
            longitude=Decimal("77.594600"),
            expiry_time=timezone.now() + timedelta(days=1),
        )

    def test_public_map_only_exposes_approximate_pickup_area(self):
        response = self.client.get(reverse("food_map"))

        self.assertContains(response, "lat: 12.97")
        self.assertContains(response, "lng: 77.59")
        self.assertNotContains(response, "12.971600")
        self.assertNotContains(response, "77.594600")
        self.assertNotContains(response, "123 Private Pickup Street")
        self.assertNotContains(response, "Private Donor Name")

    def test_ngo_gets_exact_pickup_details_only_after_approval(self):
        self.client.force_login(self.ngo)

        request_page = self.client.get(reverse("request_food", args=[self.post.pk]))
        food_request = FoodRequest.objects.create(ngo=self.ngo, food_post=self.post)
        requests_page = self.client.get(reverse("ngo_my_requests"))
        for response in (request_page, requests_page):
            self.assertNotContains(response, "123 Private Pickup Street")
            self.assertNotContains(response, "Get directions")
            self.assertNotContains(response, "Private Donor Name")

        food_request.approve()
        approved_page = self.client.get(reverse("ngo_my_requests"))

        self.assertContains(approved_page, "123 Private Pickup Street")
        self.assertContains(approved_page, "Get directions")
        self.assertContains(approved_page, "12.971600,77.594600")

    def test_volunteer_gets_exact_pickup_details_after_accepting_delivery(self):
        food_request = FoodRequest.objects.create(ngo=self.ngo, food_post=self.post)
        delivery = food_request.approve()
        self.client.force_login(self.volunteer)

        available_page = self.client.get(reverse("volunteer_dashboard"))
        self.assertNotContains(available_page, "123 Private Pickup Street")
        self.assertNotContains(available_page, "Get directions")

        delivery.volunteer = self.volunteer
        delivery.save(update_fields=["volunteer"])
        assigned_page = self.client.get(reverse("volunteer_dashboard"))

        self.assertContains(assigned_page, "123 Private Pickup Street")
        self.assertContains(assigned_page, "Get directions")
        self.assertContains(assigned_page, "12.971600,77.594600")


class DonationWeightAnalyticsTests(TestCase):
    def setUp(self):
        self.donor = CustomUser.objects.create_user(
            email="weight-donor@example.com",
            password="test-password",
            full_name="Weight Donor",
            role=CustomUser.RoleChoices.DONOR,
        )

    def create_post(
        self,
        title,
        weight_kg=None,
        status=FoodPost.StatusChoices.AVAILABLE,
    ):
        return FoodPost.objects.create(
            donor=self.donor,
            title=title,
            description="Donation for weight analytics",
            quantity=7,
            weight_kg=weight_kg,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
            status=status,
        )

    def test_only_recorded_weights_contribute_to_meal_estimate(self):
        first = self.create_post(
            "Recorded one",
            Decimal("1.20"),
            FoodPost.StatusChoices.DELIVERED,
        )
        self.create_post(
            "Historical unknown",
            status=FoodPost.StatusChoices.DELIVERED,
        )
        self.create_post("Not yet donated", Decimal("3.00"))
        self.create_post(
            "Recorded two",
            Decimal("0.60"),
            FoodPost.StatusChoices.DELIVERED,
        )

        response = self.client.get(reverse("transparency"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["recorded_weight_kg"], Decimal("1.80"))
        self.assertEqual(response.context["estimated_meals"], Decimal("4.5"))
        self.assertIsNone(FoodPost.objects.get(title="Historical unknown").weight_kg)
        self.assertEqual(first.quantity, 7)
        self.assertContains(response, "Recorded Delivered Weight")
        self.assertContains(response, "Estimated Meals Distributed")
        self.assertContains(response, "0.4 kg per meal")

    def test_dashboard_trends_and_categories_use_completed_database_records(self):
        ngo = CustomUser.objects.create_user(
            email="analytics-ngo@example.com",
            password="test-password",
            full_name="Analytics NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        volunteer = CustomUser.objects.create_user(
            email="analytics-volunteer@example.com",
            password="test-password",
            full_name="Analytics Volunteer",
            role=CustomUser.RoleChoices.VOLUNTEER,
        )
        delivered_at = timezone.now()
        for title, weight in (
            ("Measured delivery", Decimal("0.80")),
            ("Unknown historical delivery", None),
        ):
            post = self.create_post(
                title,
                weight,
                FoodPost.StatusChoices.DELIVERED,
            )
            food_request = FoodRequest.objects.create(
                ngo=ngo,
                food_post=post,
                status=FoodRequest.StatusChoices.COMPLETED,
            )
            Delivery.objects.create(
                food_request=food_request,
                volunteer=volunteer,
                status=Delivery.StatusChoices.DELIVERED,
                is_confirmed=True,
                delivered_at=delivered_at,
            )
        self.create_post("Available, not distributed", Decimal("5.00"))

        response = self.client.get(reverse("transparency"))

        self.assertEqual(response.context["recorded_weight_kg"], Decimal("0.80"))
        self.assertEqual(len(response.context["monthly_delivery_trends"]), 1)
        month = response.context["monthly_delivery_trends"][0]
        self.assertEqual(month["delivery_count"], 2)
        self.assertEqual(month["recorded_weight_kg"], Decimal("0.80"))
        self.assertEqual(month["estimated_meals"], Decimal("2.00"))
        category = response.context["category_statistics"][0]
        self.assertEqual(category["label"], "Cooked")
        self.assertEqual(category["delivered_posts"], 2)
        self.assertEqual(response.context["donor_count"], 1)
        self.assertEqual(response.context["ngo_count"], 1)
        self.assertEqual(response.context["volunteer_count"], 1)
        self.assertContains(response, "Monthly Deliveries (Last 12 Months)")
        self.assertContains(response, "Delivered Food by Category")

    def test_admin_dashboard_reports_pending_requests_from_database(self):
        ngo = CustomUser.objects.create_user(
            email="pending-analytics-ngo@example.com",
            password="test-password",
            full_name="Pending Analytics NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        admin = CustomUser.objects.create_user(
            email="pending-analytics-admin@example.com",
            password="test-password",
            full_name="Analytics Admin",
            role=CustomUser.RoleChoices.ADMIN,
        )
        post = self.create_post("Pending analytics request")
        FoodRequest.objects.create(ngo=ngo, food_post=post)
        self.client.force_login(admin)

        response = self.client.get(reverse("admin_dashboard"))

        self.assertEqual(response.context["pending_request_count"], 1)
        self.assertContains(response, "Pending Requests")

    def test_no_recorded_weights_has_explicit_empty_state(self):
        self.create_post("Unknown historical donation")

        response = self.client.get(reverse("transparency"))

        self.assertIsNone(response.context["recorded_weight_kg"])
        self.assertIsNone(response.context["estimated_meals"])
        self.assertContains(response, "Not recorded yet")
        self.assertContains(response, "No historical weight is inferred")

    def test_weight_is_optional_and_must_be_positive(self):
        post = self.create_post("Unknown remains unknown")
        self.assertIsNone(post.weight_kg)
        weight_field = FoodPost._meta.get_field("weight_kg")

        with self.assertRaises(ValidationError):
            weight_field.clean(Decimal("0.00"), post)
        self.assertIsNone(weight_field.clean(None, post))

    def test_create_and_edit_forms_keep_quantity_and_offer_separate_weight(self):
        form = FoodPostForm()

        self.assertIn("quantity", form.fields)
        self.assertIn("weight_kg", form.fields)
        self.assertFalse(form.fields["weight_kg"].required)
        self.assertEqual(form.fields["weight_kg"].widget.attrs["step"], "0.01")

        self.client.force_login(self.donor)
        add_response = self.client.get(reverse("add_food"))
        post = self.create_post("Editable donation", Decimal("2.50"))
        edit_response = self.client.get(reverse("edit_food", args=[post.pk]))

        self.assertContains(add_response, 'name="quantity"')
        self.assertContains(add_response, 'name="weight_kg"')
        self.assertContains(edit_response, 'name="quantity"')
        self.assertContains(edit_response, 'name="weight_kg"')
        self.assertContains(edit_response, 'value="2.50"')


class RecordedWeightMigrationTests(SimpleTestCase):
    def test_existing_rows_remain_unknown_without_backfill_or_default(self):
        migration = import_module("core.migrations.0005_add_recorded_weight_kg")
        add_weight = next(
            operation
            for operation in migration.Migration.operations
            if isinstance(operation, AddField)
            and operation.model_name == "foodpost"
            and operation.name == "weight_kg"
        )

        self.assertTrue(add_weight.field.null)
        self.assertFalse(add_weight.field.has_default())
        self.assertFalse(
            any(
                isinstance(operation, RunPython)
                for operation in migration.Migration.operations
            )
        )


class DeliveryAssignmentMigrationTests(SimpleTestCase):
    def test_assignment_anchor_is_nullable_and_has_no_historical_backfill(self):
        migration = import_module("core.migrations.0006_delivery_volunteer_assigned_at")
        assignment = next(
            operation
            for operation in migration.Migration.operations
            if isinstance(operation, AddField)
            and operation.model_name == "delivery"
            and operation.name == "volunteer_assigned_at"
        )

        self.assertTrue(assignment.field.null)
        self.assertTrue(assignment.field.blank)
        self.assertFalse(assignment.field.has_default())
        self.assertFalse(
            any(
                isinstance(operation, RunPython)
                for operation in migration.Migration.operations
            )
        )


class WorkflowAtomicityTests(TestCase):
    def setUp(self):
        self.donor = CustomUser.objects.create_user(
            email="workflow-donor@example.com",
            password="test-password",
            full_name="Workflow Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.ngo = CustomUser.objects.create_user(
            email="workflow-ngo@example.com",
            password="test-password",
            full_name="Workflow NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        self.volunteer = CustomUser.objects.create_user(
            email="workflow-volunteer@example.com",
            password="test-password",
            full_name="Workflow Volunteer",
            role=CustomUser.RoleChoices.VOLUNTEER,
        )
        self.post = FoodPost.objects.create(
            donor=self.donor,
            title="Workflow donation",
            description="Donation for workflow tests",
            quantity=3,
            category=FoodPost.CategoryChoices.PACKAGED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
        )
        self.food_request = FoodRequest.objects.create(
            ngo=self.ngo,
            food_post=self.post,
        )

    def test_approval_rolls_back_request_and_post_if_delivery_creation_fails(self):
        with mock.patch.object(
            Delivery.objects,
            "get_or_create",
            side_effect=RuntimeError("simulated delivery creation failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.food_request.approve()

        self.food_request.refresh_from_db()
        self.post.refresh_from_db()
        self.assertEqual(self.food_request.status, FoodRequest.StatusChoices.PENDING)
        self.assertEqual(self.post.status, FoodPost.StatusChoices.AVAILABLE)
        self.assertFalse(Delivery.objects.filter(food_request=self.food_request).exists())

    def test_delivery_completion_rolls_back_all_state_writes_on_failure(self):
        delivery = self.food_request.approve()
        delivery.assign_to_volunteer(self.volunteer)
        self.assertEqual(delivery.confirm_pickup(delivery.pickup_otp), "success")

        with mock.patch.object(
            Delivery,
            "save",
            side_effect=RuntimeError("simulated delivery save failure"),
        ):
            with self.assertRaises(RuntimeError):
                delivery.confirm_delivery(delivery.delivery_otp)

        self.food_request.refresh_from_db()
        self.post.refresh_from_db()
        delivery.refresh_from_db()
        self.assertEqual(self.food_request.status, FoodRequest.StatusChoices.APPROVED)
        self.assertEqual(self.post.status, FoodPost.StatusChoices.CLAIMED)
        self.assertFalse(delivery.delivery_confirmed)

    def test_existing_approval_and_delivery_transition_still_completes(self):
        delivery = self.food_request.approve()
        self.food_request.refresh_from_db()
        self.post.refresh_from_db()
        self.assertEqual(self.food_request.status, FoodRequest.StatusChoices.APPROVED)
        self.assertEqual(self.post.status, FoodPost.StatusChoices.CLAIMED)

        delivery.assign_to_volunteer(self.volunteer)
        self.assertEqual(delivery.confirm_pickup(delivery.pickup_otp), "success")
        delivery.delivery_otp = "123456"
        delivery.save(update_fields=["delivery_otp"])

        self.assertEqual(delivery.confirm_delivery("123456"), "success")
        self.food_request.refresh_from_db()
        self.post.refresh_from_db()
        delivery.refresh_from_db()
        self.assertEqual(self.food_request.status, FoodRequest.StatusChoices.COMPLETED)
        self.assertEqual(self.post.status, FoodPost.StatusChoices.DELIVERED)
        self.assertTrue(delivery.delivery_confirmed)


class SafeConfigurationTests(SimpleTestCase):
    def test_matching_weights_are_configurable_and_must_total_one_hundred(self):
        config = _ngo_matching_configuration(
            {
                "NGO_MATCHING_WEIGHTS": '{"distance":25,"category":30}',
                "NGO_MATCHING_MAX_DISTANCE_KM": "25",
            }
        )

        self.assertEqual(config["weights"]["distance"], 25)
        self.assertEqual(config["weights"]["category"], 30)
        self.assertEqual(sum(config["weights"].values()), 100)
        self.assertEqual(config["max_distance_km"], 25)

        with self.assertRaises(ImproperlyConfigured):
            _ngo_matching_configuration(
                {"NGO_MATCHING_WEIGHTS": '{"distance":31}'}
            )

    def test_local_debug_uses_ephemeral_secret_and_safe_hosts(self):
        config = _security_configuration({"DJANGO_DEBUG": "true"})

        self.assertTrue(config["DEBUG"])
        self.assertTrue(config["SECRET_KEY"])
        self.assertEqual(config["ALLOWED_HOSTS"], ["localhost", "127.0.0.1", "[::1]"])
        self.assertNotIn("*", config["ALLOWED_HOSTS"])

    def test_non_debug_requires_explicit_secret_and_hosts_can_be_configured(self):
        with self.assertRaises(ImproperlyConfigured):
            _security_configuration({"DJANGO_DEBUG": "false"})

        config = _security_configuration(
            {
                "DJANGO_DEBUG": "false",
                "DJANGO_SECRET_KEY": "test-only",
                "DJANGO_ALLOWED_HOSTS": "example.invalid, app.example.invalid ",
            }
        )
        self.assertFalse(config["DEBUG"])
        self.assertEqual(config["SECRET_KEY"], "test-only")
        self.assertEqual(
            config["ALLOWED_HOSTS"],
            ["example.invalid", "app.example.invalid"],
        )

    def test_invalid_security_flags_and_empty_hosts_fail_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            _security_configuration(
                {"DJANGO_DEBUG": "sometimes", "DJANGO_SECRET_KEY": "test-only"}
            )
        with self.assertRaises(ImproperlyConfigured):
            _security_configuration(
                {
                    "DJANGO_DEBUG": "false",
                    "DJANGO_SECRET_KEY": "test-only",
                    "DJANGO_ALLOWED_HOSTS": " , ",
                }
            )

    def test_sqlite_remains_default_without_opening_a_database(self):
        config = _database_configuration({})

        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], settings.BASE_DIR / "db.sqlite3")

    def test_database_url_configures_postgresql_without_connecting(self):
        config = _database_configuration(
            {
                "DATABASE_URL": (
                    "postgresql://test_user:p%40ss@example.invalid:5432/testdb"
                    "?sslmode=require"
                )
            }
        )

        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "testdb")
        self.assertEqual(config["USER"], "test_user")
        self.assertEqual(config["PASSWORD"], "p@ss")
        self.assertEqual(config["HOST"], "example.invalid")
        self.assertEqual(config["OPTIONS"], {"sslmode": "require"})
        self.assertEqual(
            _require_postgres_outside_debug(config, debug=False),
            config,
        )

    def test_postgres_environment_fields_are_supported(self):
        config = _database_configuration(
            {
                "DB_ENGINE": "postgres",
                "POSTGRES_DB": "local_test",
                "POSTGRES_USER": "local_user",
                "POSTGRES_PASSWORD": "test-only",
                "POSTGRES_HOST": "db.example.invalid",
                "POSTGRES_PORT": "5432",
            }
        )

        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "local_test")
        self.assertEqual(config["PORT"], "5432")

    def test_non_debug_configuration_cannot_fall_back_to_sqlite(self):
        sqlite_config = _database_configuration({})

        with self.assertRaises(ImproperlyConfigured):
            _require_postgres_outside_debug(sqlite_config, debug=False)
        self.assertEqual(
            _require_postgres_outside_debug(sqlite_config, debug=True),
            sqlite_config,
        )

    def test_invalid_or_incomplete_database_configuration_fails_closed(self):
        with self.assertRaises(ImproperlyConfigured):
            _database_configuration({"DATABASE_URL": "mysql://db.example.invalid/name"})
        with self.assertRaises(ImproperlyConfigured):
            _database_configuration(
                {"DATABASE_URL": "postgresql://db.example.invalid:invalid/name"}
            )
        with self.assertRaises(ImproperlyConfigured):
            _database_configuration({"DB_ENGINE": "postgresql", "POSTGRES_DB": "only-name"})


class PrivateResponseCacheTests(TestCase):
    def test_service_worker_is_served_with_root_scope(self):
        response = self.client.get(reverse("service_worker"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertContains(response, "annasetu-static-v3")

    def test_authenticated_response_is_private_and_not_stored(self):
        user = CustomUser.objects.create_user(
            email="cache-user@example.com",
            password="test-password",
            full_name="Cache User",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.client.force_login(user)

        response = self.client.get(reverse("donor_dashboard"))

        self.assertEqual(response.status_code, 200)
        directives = response["Cache-Control"].lower()
        self.assertIn("private", directives)
        self.assertIn("no-store", directives)

    def test_service_worker_only_caches_public_static_assets(self):
        service_worker = (
            Path(settings.BASE_DIR) / "static" / "js" / "service-worker.js"
        ).read_text(encoding="utf-8")

        self.assertIn("request.method !== 'GET'", service_worker)
        self.assertIn("request.mode === 'navigate'", service_worker)
        self.assertIn("url.origin !== self.location.origin", service_worker)
        self.assertIn("url.pathname.startsWith('/static/')", service_worker)
        self.assertIn("responseUrl.pathname.startsWith('/static/')", service_worker)
        self.assertIn(r"/\b(private|no-store)\b/i", service_worker)
        self.assertNotIn("const OFFLINE_URL", service_worker)


class DeliveryOtpLifecycleTests(TestCase):
    def setUp(self):
        self.donor = CustomUser.objects.create_user(
            email="otp-donor@example.com",
            password="test-password",
            full_name="OTP Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.ngo = CustomUser.objects.create_user(
            email="otp-ngo@example.com",
            password="test-password",
            full_name="OTP NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        self.volunteer = CustomUser.objects.create_user(
            email="otp-volunteer@example.com",
            password="test-password",
            full_name="OTP Volunteer",
            role=CustomUser.RoleChoices.VOLUNTEER,
        )
        self.other_volunteer = CustomUser.objects.create_user(
            email="otp-other-volunteer@example.com",
            password="test-password",
            full_name="Other Volunteer",
            role=CustomUser.RoleChoices.VOLUNTEER,
        )
        self.post = FoodPost.objects.create(
            donor=self.donor,
            title="OTP donation",
            description="Donation for OTP tests",
            quantity=2,
            category=FoodPost.CategoryChoices.PACKAGED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=2),
        )
        self.food_request = FoodRequest.objects.create(
            ngo=self.ngo,
            food_post=self.post,
        )
        self.delivery = self.food_request.approve()
        self.assigned_at = timezone.now()
        self.delivery.assign_to_volunteer(
            self.volunteer,
            assigned_at=self.assigned_at,
        )

    def test_pickup_otp_is_valid_just_before_exact_24_hour_boundary(self):
        self.assertEqual(
            self.delivery.pickup_otp_expires_at,
            self.assigned_at + timedelta(hours=24),
        )
        pickup_at = self.assigned_at + timedelta(hours=24, microseconds=-1)

        self.assertEqual(
            self.delivery.confirm_pickup(self.delivery.pickup_otp, at=pickup_at),
            "success",
        )
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.picked_up_at, pickup_at)
        self.assertEqual(
            self.delivery.confirm_pickup(self.delivery.pickup_otp, at=pickup_at),
            "invalid_transition",
        )

    def test_pickup_otp_is_rejected_at_and_after_expiry_and_never_reusable(self):
        expires_at = self.assigned_at + timedelta(hours=24)

        self.assertEqual(
            self.delivery.confirm_pickup(self.delivery.pickup_otp, at=expires_at),
            "expired_otp",
        )
        self.assertEqual(
            self.delivery.confirm_pickup(
                self.delivery.pickup_otp,
                at=expires_at + timedelta(seconds=1),
            ),
            "expired_otp",
        )
        self.delivery.refresh_from_db()
        self.assertFalse(self.delivery.pickup_confirmed)
        self.assertEqual(self.delivery.status, Delivery.StatusChoices.PENDING)

    def test_historical_assignment_without_anchor_cannot_use_legacy_otp(self):
        self.delivery.volunteer_assigned_at = None
        self.delivery.save(update_fields=["volunteer_assigned_at"])

        self.assertTrue(self.delivery.pickup_otp_is_expired())
        self.assertEqual(
            self.delivery.confirm_pickup(self.delivery.pickup_otp),
            "invalid_transition",
        )

    def test_delivery_otp_window_anchors_to_successful_pickup_not_assignment(self):
        pickup_at = self.assigned_at + timedelta(hours=5)

        self.assertEqual(
            self.delivery.confirm_pickup(self.delivery.pickup_otp, at=pickup_at),
            "success",
        )
        self.delivery.refresh_from_db()
        self.assertEqual(
            self.delivery.delivery_otp_expires_at,
            pickup_at + timedelta(hours=12),
        )
        self.assertEqual(
            self.delivery.confirm_delivery(
                self.delivery.delivery_otp,
                at=pickup_at + timedelta(hours=12, microseconds=-1),
            ),
            "success",
        )
        self.assertEqual(
            self.delivery.confirm_delivery(
                self.delivery.delivery_otp,
                at=pickup_at + timedelta(hours=12, microseconds=-1),
            ),
            "invalid_transition",
        )

    def test_delivery_otp_is_rejected_at_and_after_12_hour_boundary(self):
        pickup_at = self.assigned_at + timedelta(hours=3)
        self.assertEqual(
            self.delivery.confirm_pickup(self.delivery.pickup_otp, at=pickup_at),
            "success",
        )
        expires_at = pickup_at + timedelta(hours=12)

        self.assertEqual(
            self.delivery.confirm_delivery(self.delivery.delivery_otp, at=expires_at),
            "expired_otp",
        )
        self.assertEqual(
            self.delivery.confirm_delivery(
                self.delivery.delivery_otp,
                at=expires_at + timedelta(seconds=1),
            ),
            "expired_otp",
        )
        self.delivery.refresh_from_db()
        self.assertFalse(self.delivery.delivery_confirmed)

    def test_unauthorized_volunteer_cannot_use_assigned_delivery(self):
        self.client.force_login(self.other_volunteer)

        response = self.client.post(
            reverse("confirm_pickup", args=[self.delivery.pk]),
            {"otp": self.delivery.pickup_otp},
        )

        self.assertEqual(response.status_code, 404)
        self.delivery.refresh_from_db()
        self.assertFalse(self.delivery.pickup_confirmed)

    def test_donor_sees_pickup_code_only_after_assignment(self):
        open_post = FoodPost.objects.create(
            donor=self.donor,
            title="Pending assignment donation",
            description="Test code visibility before assignment",
            quantity=1,
            category=FoodPost.CategoryChoices.PACKAGED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=2),
        )
        open_request = FoodRequest.objects.create(
            ngo=self.ngo,
            food_post=open_post,
        )
        open_delivery = open_request.approve()
        self.client.force_login(self.donor)

        before_assignment = self.client.get(reverse("donor_requests"))
        self.assertContains(before_assignment, "Shown after a volunteer accepts")
        self.assertNotContains(before_assignment, open_delivery.pickup_otp)

        open_delivery.assign_to_volunteer(self.volunteer)
        after_assignment = self.client.get(reverse("donor_requests"))
        self.assertContains(after_assignment, open_delivery.pickup_otp)
        self.assertContains(after_assignment, "Share with the assigned volunteer")

    def test_volunteer_dashboard_exposes_accessible_tabs_and_labeled_otp(self):
        self.client.force_login(self.volunteer)

        response = self.client.get(reverse("volunteer_dashboard"))

        self.assertContains(response, 'role="tablist"')
        self.assertContains(response, 'aria-selected="true"')
        self.assertContains(response, 'role="tabpanel"')
        self.assertContains(response, 'for="pickup-otp-')
        self.assertContains(response, 'autocomplete="one-time-code"')
        self.assertContains(response, "Pickup OTP (6 digits)")

    def test_non_volunteer_cannot_accept_and_repeat_assignment_is_rejected(self):
        unassigned_request = FoodRequest.objects.create(
            ngo=self.ngo,
            food_post=FoodPost.objects.create(
                donor=self.donor,
                title="Second donation",
                description="Assignment authorization test",
                quantity=1,
                category=FoodPost.CategoryChoices.PACKAGED,
                image="",
                location="Bengaluru",
                expiry_time=timezone.now() + timedelta(days=2),
            ),
        )
        open_delivery = unassigned_request.approve()
        self.client.force_login(self.ngo)
        response = self.client.post(
            reverse("accept_delivery", args=[open_delivery.pk])
        )
        self.assertEqual(response.status_code, 302)
        open_delivery.refresh_from_db()
        self.assertIsNone(open_delivery.volunteer_id)

        open_delivery.assign_to_volunteer(self.volunteer)
        with self.assertRaises(ValidationError):
            open_delivery.assign_to_volunteer(self.other_volunteer)
        open_delivery.refresh_from_db()
        self.assertEqual(open_delivery.volunteer_id, self.volunteer.pk)


class RoleAccessControlTests(TestCase):
    def test_registration_does_not_offer_admin_role(self):
        form = CustomRegistrationForm()

        self.assertNotIn(
            CustomUser.RoleChoices.ADMIN,
            [role for role, _label in form.fields["role"].choices],
        )

    def test_logout_requires_post_and_post_invalidates_session(self):
        user = CustomUser.objects.create_user(
            email="logout-user@example.com",
            password="test-password",
            full_name="Logout User",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.client.force_login(user)

        get_response = self.client.get(reverse("logout"))
        self.assertEqual(get_response.status_code, 405)
        self.assertTrue(self.client.session.get("_auth_user_id"))

        post_response = self.client.post(reverse("logout"))
        self.assertEqual(post_response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_role_cannot_enter_another_roles_dashboard_or_manage_another_donor_post(self):
        first_donor = CustomUser.objects.create_user(
            email="owner-donor@example.com",
            password="test-password",
            full_name="Owner Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        other_donor = CustomUser.objects.create_user(
            email="other-donor@example.com",
            password="test-password",
            full_name="Other Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        ngo = CustomUser.objects.create_user(
            email="role-ngo@example.com",
            password="test-password",
            full_name="Role NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        post = FoodPost.objects.create(
            donor=first_donor,
            title="Owned donation",
            description="Ownership check",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
        )
        self.client.force_login(ngo)
        dashboard_response = self.client.get(reverse("donor_dashboard"))
        self.assertEqual(dashboard_response.status_code, 302)

        self.client.force_login(other_donor)
        edit_response = self.client.get(reverse("edit_food", args=[post.pk]))
        self.assertEqual(edit_response.status_code, 404)


class EmailVerificationAndPasswordResetTests(TestCase):
    @override_settings(
        DEBUG=True,
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_registration_requires_email_verification_before_login(self):
        response = self.client.post(
            reverse("register"),
            {
                "full_name": "New Donor",
                "email": "new-donor@example.com",
                "phone_number": "+919876543210",
                "role": CustomUser.RoleChoices.DONOR,
                "password1": "A-Test-Password-123!",
                "password2": "A-Test-Password-123!",
            },
        )

        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        user = CustomUser.objects.get(email="new-donor@example.com")
        self.assertFalse(user.email_verified)
        self.assertFalse("_auth_user_id" in self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("verify-email/", mail.outbox[0].body)
        verification_response = self.client.get(reverse("login"))
        verification_url = verification_response.context["development_verification_url"]
        token = verification_url.rstrip("/").rsplit("/", 1)[-1]
        verify_path = reverse("verify_email", kwargs={"token": token})

        login_response = self.client.post(
            reverse("login"),
            {
                "identifier": user.email,
                "password": "A-Test-Password-123!",
            },
            follow=True,
        )
        self.assertFalse("_auth_user_id" in self.client.session)
        self.assertContains(login_response, "Please verify your email")
        self.assertEqual(len(mail.outbox), 2)

        self.client.get(verify_path)
        user.refresh_from_db()
        self.assertFalse(user.email_verified)

        verify_response = self.client.post(verify_path)
        self.assertRedirects(verify_response, reverse("login"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertTrue(user.email_verified)

        successful_login = self.client.post(
            reverse("login"),
            {
                "identifier": user.email,
                "password": "A-Test-Password-123!",
            },
        )
        self.assertRedirects(
            successful_login,
            user.get_dashboard_url(),
            fetch_redirect_response=False,
        )

    def test_existing_accounts_remain_verified_and_can_log_in(self):
        user = CustomUser.objects.create_user(
            email="existing-user@example.com",
            password="A-Test-Password-123!",
            full_name="Existing User",
            role=CustomUser.RoleChoices.NGO,
        )

        self.assertTrue(user.email_verified)
        response = self.client.post(
            reverse("login"),
            {
                "identifier": user.email,
                "password": "A-Test-Password-123!",
            },
        )

        self.assertRedirects(
            response,
            user.get_dashboard_url(),
            fetch_redirect_response=False,
        )

    def test_invalid_and_expired_verification_links_are_rejected(self):
        user = CustomUser.objects.create_user(
            email="pending-user@example.com",
            password="A-Test-Password-123!",
            full_name="Pending User",
            role=CustomUser.RoleChoices.DONOR,
            email_verified=False,
        )
        token = signing.dumps(
            {"user_id": user.pk, "email": user.email},
            salt="annasetu.email-verification",
        )

        invalid_response = self.client.get(
            reverse("verify_email", kwargs={"token": token + "tampered"})
        )
        self.assertRedirects(invalid_response, reverse("login"), fetch_redirect_response=False)

        with mock.patch("django.core.signing.time.time", return_value=1_000):
            expired_token = signing.dumps(
                {"user_id": user.pk, "email": user.email},
                salt="annasetu.email-verification",
            )
        with mock.patch("django.core.signing.time.time", return_value=87_401):
            expired_response = self.client.get(
                reverse("verify_email", kwargs={"token": expired_token})
            )

        user.refresh_from_db()
        self.assertFalse(user.email_verified)
        self.assertRedirects(expired_response, reverse("login"), fetch_redirect_response=False)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_reset_sends_links_only_for_verified_accounts(self):
        verified_user = CustomUser.objects.create_user(
            email="verified-reset@example.com",
            password="A-Test-Password-123!",
            full_name="Verified User",
            role=CustomUser.RoleChoices.DONOR,
        )
        CustomUser.objects.create_user(
            email="unverified-reset@example.com",
            password="A-Test-Password-123!",
            full_name="Unverified User",
            role=CustomUser.RoleChoices.DONOR,
            email_verified=False,
        )

        response = self.client.post(
            reverse("password_reset"),
            {"email": "unverified-reset@example.com"},
            follow=True,
        )
        self.assertContains(response, "If a verified account matches")
        self.assertEqual(len(mail.outbox), 0)

        response = self.client.post(
            reverse("password_reset"),
            {"email": verified_user.email},
            follow=True,
        )
        self.assertContains(response, "If a verified account matches")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("password-reset/confirm/", mail.outbox[0].body)
        reset_url = next(
            line
            for line in mail.outbox[0].body.splitlines()
            if "/password-reset/confirm/" in line
        )
        reset_path = urlsplit(reset_url).path

        confirm_response = self.client.get(reset_path, follow=True)
        self.assertContains(confirm_response, "Choose a new password")
        complete_response = self.client.post(
            confirm_response.request["PATH_INFO"],
            {
                "new_password1": "Another-Test-Password-456!",
                "new_password2": "Another-Test-Password-456!",
            },
            follow=True,
        )

        verified_user.refresh_from_db()
        self.assertTrue(verified_user.check_password("Another-Test-Password-456!"))
        self.assertContains(complete_response, "Password updated")


class LifecycleMatchingTests(TestCase):
    def test_matcher_excludes_expired_posts_from_prioritized_and_expiring_lists(self):
        donor = CustomUser.objects.create_user(
            email="matching-donor@example.com",
            password="test-password",
            full_name="Matching Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        active = FoodPost.objects.create(
            donor=donor,
            title="Active soon",
            description="Active post",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(hours=2),
        )
        expired = FoodPost.objects.create(
            donor=donor,
            title="Already expired",
            description="Expired post",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() - timedelta(seconds=1),
        )
        matcher = FoodMatcher()

        self.assertEqual(list(matcher.get_priority_posts()), [active])
        self.assertEqual(list(matcher.get_expiring_soon(6)), [active])
        self.assertNotIn(expired, matcher.get_priority_posts())

    def test_stale_or_repeated_request_approval_is_rejected(self):
        donor = CustomUser.objects.create_user(
            email="approval-donor@example.com",
            password="test-password",
            full_name="Approval Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        ngo = CustomUser.objects.create_user(
            email="approval-ngo@example.com",
            password="test-password",
            full_name="Approval NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        post = FoodPost.objects.create(
            donor=donor,
            title="Approval donation",
            description="Approval test",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
        )
        food_request = FoodRequest.objects.create(ngo=ngo, food_post=post)

        delivery = food_request.approve()

        self.assertEqual(food_request.status, FoodRequest.StatusChoices.APPROVED)
        self.assertEqual(Delivery.objects.filter(food_request=food_request).count(), 1)
        with self.assertRaises(ValidationError):
            food_request.approve()
        self.assertEqual(Delivery.objects.filter(food_request=food_request).count(), 1)
        self.assertEqual(delivery.food_request_id, food_request.pk)


class HaversineMatchingTests(SimpleTestCase):
    def test_distance_uses_haversine_and_rejects_missing_or_invalid_coordinates(self):
        distance = haversine_distance_km(0, 0, 0, 1)

        self.assertAlmostEqual(distance, 111.195, delta=0.1)
        self.assertEqual(haversine_distance_km(12.9, 77.5, 12.9, 77.5), 0)
        self.assertIsNone(haversine_distance_km(None, 0, 0, 0))
        self.assertIsNone(haversine_distance_km(91, 0, 0, 0))
        self.assertIsNone(haversine_distance_km(0, float("nan"), 0, 0))

    def test_distance_handles_dateline_wrapping(self):
        distance = haversine_distance_km(0, 179.9, 0, -179.9)

        self.assertAlmostEqual(distance, 22.239, delta=0.1)


class NGOMatchingServiceTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.donor = CustomUser.objects.create_user(
            email="match-donor@example.com",
            password="test-password",
            full_name="Match Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.ngo = self.create_ngo(
            "near",
            latitude=Decimal("12.971600"),
            longitude=Decimal("77.594600"),
            supported_categories=["cooked"],
            max_quantity_per_donation=10,
            preferred_quantity_per_donation=5,
            pickup_lead_time_minutes=20,
            accepting_donations=True,
        )
        self.service = NGOMatchingService(now=self.now)

    def create_ngo(self, suffix, **profile_overrides):
        user = CustomUser.objects.create_user(
            email=f"match-{suffix}@example.com",
            password="test-password",
            full_name=f"Match {suffix}",
            role=CustomUser.RoleChoices.NGO,
        )
        profile = {
            "latitude": Decimal("12.971600"),
            "longitude": Decimal("77.594600"),
            "supported_categories": ["cooked"],
            "max_quantity_per_donation": 10,
            "preferred_quantity_per_donation": 5,
            "pickup_lead_time_minutes": 20,
            "accepting_donations": True,
        }
        profile.update(profile_overrides)
        return NGOProfile.objects.create(user=user, **profile)

    def create_post(self, title="Cooked donation", **overrides):
        post = {
            "donor": self.donor,
            "title": title,
            "description": "Matching test donation",
            "quantity": 5,
            "category": FoodPost.CategoryChoices.COOKED,
            "image": "",
            "location": "Private pickup location",
            "latitude": Decimal("12.971600"),
            "longitude": Decimal("77.594600"),
            "expiry_time": self.now + timedelta(hours=12),
        }
        post.update(overrides)
        return FoodPost.objects.create(**post)

    def test_recommendations_require_category_capacity_availability_and_feasible_expiry(self):
        compatible = self.create_post(title="Compatible")
        self.create_post(
            title="Wrong category",
            category=FoodPost.CategoryChoices.RAW,
        )
        self.create_post(title="Over capacity", quantity=11)
        self.create_post(
            title="Expired",
            expiry_time=self.now - timedelta(seconds=1),
        )
        self.create_post(
            title="Too little collection time",
            expiry_time=self.now + timedelta(minutes=20),
        )
        self.create_post(
            title="Missing pickup location",
            latitude=None,
            longitude=None,
        )
        self.create_post(
            title="Already reserved",
            status=FoodPost.StatusChoices.CLAIMED,
        )

        other_ngo = self.create_ngo("interested")
        FoodRequest.objects.create(ngo=other_ngo.user, food_post=compatible)

        results = self.service.recommendations_for_ngo(self.ngo)

        self.assertEqual([result.food_post for result in results], [compatible])

    def test_matching_score_uses_configured_weights_and_real_profile_values(self):
        post = self.create_post()

        with override_settings(
            NGO_MATCHING_WEIGHTS={
                "distance": 30,
                "category": 25,
                "availability_capacity": 20,
                "expiry_urgency": 15,
                "quantity_compatibility": 10,
            }
        ):
            result = NGOMatchingService(now=self.now).recommendations_for_ngo(
                self.ngo
            )[0]

        self.assertEqual(result.food_post, post)
        self.assertEqual(result.matching_score, 87.5)
        self.assertIn("accepts cooked", result.match_explanation)
        self.assertIn("estimated pickup", result.match_explanation)
        self.assertIn("before expiry", result.match_explanation)

    def test_matching_filters_apply_category_distance_quantity_and_expiry(self):
        matching = self.create_post(title="Filtered match")
        self.create_post(
            title="Too far",
            latitude=Decimal("13.100000"),
            longitude=Decimal("77.594600"),
        )
        self.create_post(title="Too much", quantity=8)
        self.create_post(
            title="Too late",
            expiry_time=self.now + timedelta(hours=36),
        )
        form = NGORecommendationFilterForm(
            {
                "category": "cooked",
                "max_distance_km": "5",
                "quantity_min": "4",
                "quantity_max": "6",
                "expiry_within_hours": "24",
            },
            max_distance_km=50,
        )

        self.assertTrue(form.is_valid(), form.errors)
        results = self.service.recommendations_for_ngo(
            self.ngo,
            filters=form.cleaned_data,
        )

        self.assertEqual([result.food_post for result in results], [matching])

    def test_distance_filter_cannot_exceed_configured_matching_limit(self):
        form = NGORecommendationFilterForm(
            {"max_distance_km": "51"},
            max_distance_km=50,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("max_distance_km", form.errors)

    def test_filter_form_rejects_invalid_ranges_and_profile_requires_complete_data(self):
        invalid_filters = NGORecommendationFilterForm(
            {"quantity_min": "10", "quantity_max": "2"},
            max_distance_km=50,
        )
        self.assertFalse(invalid_filters.is_valid())

        incomplete = NGOProfileForm(
            {
                "accepting_donations": "on",
                "latitude": "12.971600",
                "longitude": "",
                "supported_categories": ["cooked"],
                "max_quantity_per_donation": "10",
                "preferred_quantity_per_donation": "5",
                "pickup_lead_time_minutes": "20",
            },
            instance=self.ngo,
        )
        self.assertFalse(incomplete.is_valid())
        self.assertIn("longitude", incomplete.errors)

    def test_missing_ngo_or_food_coordinates_never_produce_a_match(self):
        post = self.create_post()
        self.ngo.latitude = None
        self.ngo.longitude = None
        self.ngo.save(update_fields=["latitude", "longitude"])

        self.assertEqual(self.service.recommendations_for_ngo(self.ngo), [])

        self.ngo.latitude = Decimal("12.971600")
        self.ngo.longitude = Decimal("77.594600")
        self.ngo.save(update_fields=["latitude", "longitude"])
        post.latitude = None
        post.longitude = None
        post.save(update_fields=["latitude", "longitude"])
        self.assertEqual(self.service.recommendations_for_ngo(self.ngo), [])

    def test_candidate_search_finds_valid_matches_across_the_dateline(self):
        self.ngo.latitude = Decimal("0")
        self.ngo.longitude = Decimal("179.900000")
        self.ngo.save(update_fields=["latitude", "longitude"])
        post = self.create_post(
            title="Across the date line",
            latitude=Decimal("0"),
            longitude=Decimal("-179.900000"),
        )

        recommendations = self.service.recommendations_for_ngo(self.ngo)

        self.assertEqual([item.food_post for item in recommendations], [post])

    def test_profile_availability_and_missing_preferences_are_not_matches(self):
        post = self.create_post()
        self.ngo.accepting_donations = False
        self.ngo.save(update_fields=["accepting_donations"])
        self.assertEqual(self.service.recommendations_for_ngo(self.ngo), [])

        self.ngo.accepting_donations = True
        self.ngo.supported_categories = []
        self.ngo.save(update_fields=["accepting_donations", "supported_categories"])
        self.assertEqual(self.service.recommendations_for_ngo(self.ngo), [])
        self.assertEqual(self.service.suitable_ngo_counts([post]), {post.pk: 0})

    def test_expiry_priority_and_ngo_score_distance_ranking_are_deterministic(self):
        urgent = self.create_post(
            title="Urgent",
            expiry_time=self.now + timedelta(hours=2),
        )
        later = self.create_post(
            title="Later",
            latitude=Decimal("12.980000"),
            expiry_time=self.now + timedelta(hours=20),
        )
        far_ngo = self.create_ngo(
            "far",
            latitude=Decimal("13.000000"),
            longitude=Decimal("77.594600"),
        )

        food_recommendations = self.service.recommendations_for_ngo(self.ngo)
        ngo_recommendations = self.service.recommendations_for_post(urgent)

        self.assertEqual(
            [result.food_post for result in food_recommendations],
            [urgent, later],
        )
        self.assertEqual(
            [result.ngo_profile for result in ngo_recommendations],
            [self.ngo, far_ngo],
        )
        self.assertGreater(
            ngo_recommendations[0].matching_score,
            ngo_recommendations[1].matching_score,
        )

    def test_donor_suitable_ngo_counts_use_one_profile_query_for_many_posts(self):
        first = self.create_post(title="First")
        second = self.create_post(title="Second")

        with self.assertNumQueries(1):
            counts = self.service.suitable_ngo_counts([first, second])

        self.assertEqual(counts, {first.pk: 1, second.pk: 1})

    def test_ngo_dashboard_and_recommendation_map_preserve_location_privacy(self):
        post = self.create_post(
            title="Dashboard recommendation",
            location="123 Private Pickup Street",
        )
        self.client.force_login(self.ngo.user)

        dashboard = self.client.get(reverse("ngo_dashboard"))

        self.assertContains(dashboard, "Recommended Donations")
        self.assertContains(dashboard, "Dashboard recommendation")
        self.assertContains(dashboard, "Request Donation")
        self.assertContains(dashboard, "View approximate areas on map")
        self.assertNotContains(dashboard, "123 Private Pickup Street")
        self.assertNotContains(dashboard, "12.971600")
        self.assertEqual(dashboard.context["recommendations"][0].food_post, post)

        recommendation_map = self.client.get(
            reverse("food_map") + "?recommended=1"
        )
        self.assertContains(recommendation_map, "Recommended Donation Map")
        self.assertContains(recommendation_map, "lat: 12.97")
        self.assertNotContains(recommendation_map, "12.971600")
        self.assertNotContains(recommendation_map, "123 Private Pickup Street")

    def test_recommendation_map_requires_an_authenticated_ngo(self):
        anonymous_response = self.client.get(
            reverse("food_map") + "?recommended=1"
        )
        self.assertRedirects(
            anonymous_response,
            reverse("login"),
            fetch_redirect_response=False,
        )

        self.client.force_login(self.donor)
        donor_response = self.client.get(
            reverse("food_map") + "?recommended=1"
        )
        self.assertRedirects(
            donor_response,
            reverse("dashboard"),
            fetch_redirect_response=False,
        )

    def test_donor_dashboard_shows_suitable_counts_and_request_states_without_approval(self):
        post = self.create_post(title="Donor matching summary")
        other_ngo = self.create_ngo(
            "wrong-category",
            supported_categories=["raw"],
        )
        FoodRequest.objects.create(
            ngo=self.ngo.user,
            food_post=post,
            status=FoodRequest.StatusChoices.PENDING,
        )
        FoodRequest.objects.create(
            ngo=other_ngo.user,
            food_post=post,
            status=FoodRequest.StatusChoices.REJECTED,
        )
        approved_post = self.create_post(title="Approved request summary")
        approved_request = FoodRequest.objects.create(
            ngo=self.ngo.user,
            food_post=approved_post,
        )
        approved_request.approve()
        self.client.force_login(self.donor)

        response = self.client.get(reverse("donor_dashboard"))

        self.assertContains(response, "Suitable NGOs")
        self.assertContains(response, "Requests: 2 total")
        self.assertContains(response, "1 pending")
        self.assertContains(response, "1 approved")
        self.assertContains(response, "1 rejected")
        self.assertEqual(response.context["pending_count"], 1)
        self.assertEqual(response.context["approved_request_count"], 1)
        self.assertEqual(response.context["rejected_request_count"], 1)
        posts_by_id = {item.pk: item for item in response.context["posts"]}
        self.assertEqual(posts_by_id[post.pk].suitable_ngo_count, 1)
        post.refresh_from_db()
        self.assertEqual(post.status, FoodPost.StatusChoices.AVAILABLE)

    def test_recommendation_request_stays_pending_until_donor_approves(self):
        post = self.create_post(title="Request flow recommendation")
        self.client.force_login(self.ngo.user)

        confirm_response = self.client.get(
            reverse("request_food", args=[post.pk])
        )
        self.assertEqual(confirm_response.status_code, 200)
        response = self.client.post(
            reverse("request_food", args=[post.pk]),
            {"message": "We can collect this donation."},
        )

        food_request = FoodRequest.objects.get(ngo=self.ngo.user, food_post=post)
        post.refresh_from_db()
        self.assertRedirects(
            response,
            reverse("ngo_my_requests"),
            fetch_redirect_response=False,
        )
        self.assertEqual(food_request.status, FoodRequest.StatusChoices.PENDING)
        self.assertEqual(post.status, FoodPost.StatusChoices.AVAILABLE)


class CompetingApprovalTransactionTests(TransactionTestCase):
    def setUp(self):
        self.donor = CustomUser.objects.create_user(
            email="concurrent-donor@example.com",
            password="test-password",
            full_name="Concurrent Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        self.ngos = [
            CustomUser.objects.create_user(
                email=f"concurrent-ngo-{index}@example.com",
                password="test-password",
                full_name=f"Concurrent NGO {index}",
                role=CustomUser.RoleChoices.NGO,
            )
            for index in range(2)
        ]
        self.post = FoodPost.objects.create(
            donor=self.donor,
            title="Competing approval donation",
            description="Only one request can reserve this post.",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
        )
        self.requests = [
            FoodRequest.objects.create(ngo=ngo, food_post=self.post)
            for ngo in self.ngos
        ]

    def test_only_one_of_two_pending_requests_can_reserve_the_food_post(self):
        delivery = self.requests[0].approve()

        with self.assertRaises(ValidationError):
            self.requests[1].approve()

        self.post.refresh_from_db()
        self.assertEqual(self.post.status, FoodPost.StatusChoices.CLAIMED)
        self.assertEqual(Delivery.objects.filter(food_request__food_post=self.post).count(), 1)
        self.assertEqual(delivery.food_request_id, self.requests[0].pk)

    @skipUnless(
        connection.features.has_select_for_update,
        "The configured database does not provide row-level SELECT FOR UPDATE locks.",
    )
    def test_concurrent_approvals_create_only_one_delivery(self):
        barrier = Barrier(2)

        def approve_request(request_id):
            close_old_connections()
            try:
                food_request = FoodRequest.objects.get(pk=request_id)
                barrier.wait(timeout=10)
                try:
                    food_request.approve()
                    return "approved"
                except ValidationError:
                    return "unavailable"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    approve_request,
                    [food_request.pk for food_request in self.requests],
                )
            )

        self.assertCountEqual(results, ["approved", "unavailable"])
        self.assertEqual(Delivery.objects.filter(food_request__food_post=self.post).count(), 1)


class NotificationSafetyTests(SimpleTestCase):
    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_email_content_is_delivered_without_logging_otp_or_recipient(self):
        mail.outbox = []

        with self.assertLogs("delivery.services.notification", level="INFO") as logs:
            notify(
                recipient="private@example.invalid",
                subject="Verification",
                message="OTP 012345",
            )

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("012345", mail.outbox[0].body)
        log_output = "\n".join(logs.output)
        self.assertNotIn("012345", log_output)
        self.assertNotIn("private@example.invalid", log_output)

    def test_unconfigured_smtp_is_skipped_without_logging_message_content(self):
        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
            EMAIL_HOST="",
        ):
            with self.assertLogs(
                "delivery.services.notification",
                level="WARNING",
            ) as logs:
                notify(
                    recipient="private@example.invalid",
                    subject="Verification",
                    message="OTP 098765",
                )

        self.assertNotIn("098765", "\n".join(logs.output))
        self.assertNotIn("private@example.invalid", "\n".join(logs.output))
        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
            EMAIL_HOST="",
        ):
            self.assertFalse(
                notify(
                    recipient="private@example.invalid",
                    subject="Verification",
                    message="OTP 098765",
                )
            )

    def test_unsupported_sms_is_not_simulated_as_delivery(self):
        with self.assertRaises(ImproperlyConfigured):
            notify(
                recipient="not-a-real-phone",
                subject="Verification",
                message="OTP 111111",
                method="sms",
            )


class NotificationWorkflowTests(TestCase):
    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_delivery_otp_is_sent_to_ngo_only_after_successful_pickup(self):
        donor = CustomUser.objects.create_user(
            email="notice-donor@example.com",
            password="test-password",
            full_name="Notice Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        ngo = CustomUser.objects.create_user(
            email="notice-ngo@example.com",
            password="test-password",
            full_name="Notice NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        volunteer = CustomUser.objects.create_user(
            email="notice-volunteer@example.com",
            password="test-password",
            full_name="Notice Volunteer",
            role=CustomUser.RoleChoices.VOLUNTEER,
        )
        post = FoodPost.objects.create(
            donor=donor,
            title="Notification donation",
            description="Notification timing test",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
        )
        food_request = FoodRequest.objects.create(ngo=ngo, food_post=post)
        mail.outbox = []
        self.client.force_login(donor)

        self.client.post(
            reverse("handle_request", args=[food_request.pk]),
            {"action": "approve"},
        )
        delivery = Delivery.objects.get(food_request=food_request)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn(delivery.delivery_otp, mail.outbox[0].body)

        self.client.force_login(volunteer)
        self.client.post(reverse("accept_delivery", args=[delivery.pk]))
        self.assertNotIn(delivery.delivery_otp, mail.outbox[1].body)
        self.client.post(
            reverse("confirm_pickup", args=[delivery.pk]),
            {"otp": delivery.pickup_otp},
        )
        self.assertEqual(len(mail.outbox), 3)
        self.assertIn(delivery.delivery_otp, mail.outbox[2].body)

    def test_request_success_is_distinguished_from_failed_email_notification(self):
        donor = CustomUser.objects.create_user(
            email="notice-failure-donor@example.com",
            password="test-password",
            full_name="Notice Failure Donor",
            role=CustomUser.RoleChoices.DONOR,
        )
        ngo = CustomUser.objects.create_user(
            email="notice-failure-ngo@example.com",
            password="test-password",
            full_name="Notice Failure NGO",
            role=CustomUser.RoleChoices.NGO,
        )
        post = FoodPost.objects.create(
            donor=donor,
            title="Notification failure donation",
            description="Notification failure test",
            quantity=1,
            category=FoodPost.CategoryChoices.COOKED,
            image="",
            location="Bengaluru",
            expiry_time=timezone.now() + timedelta(days=1),
        )
        self.client.force_login(ngo)

        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
            EMAIL_HOST="",
        ):
            response = self.client.post(
                reverse("request_food", args=[post.pk]),
                follow=True,
            )

        self.assertTrue(
            FoodRequest.objects.filter(ngo=ngo, food_post=post).exists()
        )
        messages_text = [str(message) for message in response.context["messages"]]
        self.assertTrue(any("request submitted" in message.lower() for message in messages_text))
        self.assertTrue(any("notification could not be sent" in message.lower() for message in messages_text))
