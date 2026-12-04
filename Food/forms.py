from django import forms

from core.models import FoodPost
from core.validators import validate_image_upload_size


class FoodPostForm(forms.ModelForm):
    class Meta:
        model = FoodPost
        fields = [
            "title",
            "description",
            "quantity",
            "weight_kg",
            "category",
            "image",
            "location",
            "expiry_time",
        ]
        widgets = {
            "expiry_time": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "weight_kg": forms.NumberInput(
                attrs={"type": "number", "min": "0.01", "step": "0.01"}
            ),
        }
        labels = {
            "weight_kg": "Recorded weight (kg)",
        }
        help_texts = {
            "weight_kg": "Optional. Enter a measured weight; unknown historical weights are not estimated.",
            "image": "Upload a valid image no larger than 5 MB.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["expiry_time"].input_formats = ["%Y-%m-%dT%H:%M"]
        self.fields["image"].validators.append(validate_image_upload_size)

