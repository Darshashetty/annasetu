from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.urls import reverse
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from .models import CustomUser, FoodPost, FoodRequest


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
