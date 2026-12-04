from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase


class FoodMapTemplateTests(SimpleTestCase):
    def test_map_popup_includes_pickup_location_and_directions(self):
        post = SimpleNamespace(
            latitude=Decimal("12.971600"),
            longitude=Decimal("77.594600"),
            title="Cooked meals",
            location="Bengaluru",
            donor=SimpleNamespace(full_name="Food donor"),
            quantity=5,
            get_category_display=lambda: "Cooked",
        )

        html = render_to_string("food_map.html", {"posts": [post]})

        self.assertIn('location: "Bengaluru"', html)
        self.assertIn("Get directions", html)
        self.assertIn("https://www.google.com/maps/dir/?api=1&destination=", html)
        self.assertIn("encodeURIComponent(p.lat + ',' + p.lng)", html)
