from decimal import Decimal

from django import forms
from django.contrib.auth.forms import PasswordResetForm, UserCreationForm
from django.core.validators import MaxValueValidator

from core.models import CustomUser, FoodPost, NGOProfile
from core.validators import validate_image_upload_size


class CustomRegistrationForm(UserCreationForm):
    ROLE_CHOICES = [
        (CustomUser.RoleChoices.DONOR, "Donor"),
        (CustomUser.RoleChoices.NGO, "NGO"),
        (CustomUser.RoleChoices.VOLUNTEER, "Volunteer"),
    ]

    full_name = forms.CharField(max_length=255)
    email = forms.EmailField()
    phone_number = forms.CharField(max_length=20, required=False)
    role = forms.ChoiceField(choices=ROLE_CHOICES)
    profile_pic = forms.ImageField(
        required=False,
        validators=[validate_image_upload_size],
        help_text="Upload a valid image no larger than 5 MB.",
    )

    class Meta:
        model = CustomUser
        fields = (
            "full_name",
            "email",
            "phone_number",
            "role",
            "profile_pic",
            "password1",
            "password2",
        )

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if CustomUser.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.full_name = self.cleaned_data["full_name"]
        user.email = self.cleaned_data["email"]
        user.phone_number = self.cleaned_data.get("phone_number") or None
        user.role = self.cleaned_data["role"]
        user.profile_pic = self.cleaned_data.get("profile_pic")
        if commit:
            user.save()
        return user


class CustomLoginForm(forms.Form):
    identifier = forms.CharField(label="Email or Phone Number")
    password = forms.CharField(widget=forms.PasswordInput)


class VerifiedPasswordResetForm(PasswordResetForm):
    def get_users(self, email):
        for user in super().get_users(email):
            if user.email_verified:
                yield user


class ProfileUpdateForm(forms.ModelForm):
    remove_profile_pic = forms.BooleanField(required=False)

    class Meta:
        model = CustomUser
        fields = ("full_name", "phone_number", "profile_pic")
        widgets = {
            "phone_number": forms.TextInput(attrs={"placeholder": "+91XXXXXXXXXX"}),
        }
        help_texts = {
            "profile_pic": "Upload a valid image no larger than 5 MB.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["profile_pic"].validators.append(validate_image_upload_size)

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get("remove_profile_pic"):
            user.profile_pic = None
        if commit:
            user.save()
        return user


class NGOProfileForm(forms.ModelForm):
    supported_categories = forms.MultipleChoiceField(
        choices=FoodPost.CategoryChoices.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Food categories you accept",
    )

    class Meta:
        model = NGOProfile
        fields = (
            "latitude",
            "longitude",
            "supported_categories",
            "max_quantity_per_donation",
            "preferred_quantity_per_donation",
            "pickup_lead_time_minutes",
            "accepting_donations",
        )
        widgets = {
            "latitude": forms.NumberInput(
                attrs={"min": "-90", "max": "90", "step": "0.000001"}
            ),
            "longitude": forms.NumberInput(
                attrs={"min": "-180", "max": "180", "step": "0.000001"}
            ),
            "max_quantity_per_donation": forms.NumberInput(
                attrs={"min": "1", "step": "1"}
            ),
            "preferred_quantity_per_donation": forms.NumberInput(
                attrs={"min": "1", "step": "1"}
            ),
            "pickup_lead_time_minutes": forms.NumberInput(
                attrs={"min": "1", "max": "1440", "step": "1"}
            ),
        }
        labels = {
            "latitude": "NGO location latitude",
            "longitude": "NGO location longitude",
            "max_quantity_per_donation": "Maximum quantity per donation",
            "preferred_quantity_per_donation": "Preferred quantity per donation",
            "pickup_lead_time_minutes": "Typical pickup preparation time (minutes)",
            "accepting_donations": "Currently accepting donation requests",
        }
        help_texts = {
            "max_quantity_per_donation": (
                "Use the same item/count unit used for donation quantity."
            ),
            "preferred_quantity_per_donation": (
                "The quantity your NGO would prefer to receive in one donation."
            ),
            "pickup_lead_time_minutes": (
                "Your usual time to prepare a pickup; travel time is estimated separately."
            ),
        }

    def clean(self):
        cleaned_data = super().clean()
        latitude = cleaned_data.get("latitude")
        longitude = cleaned_data.get("longitude")
        categories = cleaned_data.get("supported_categories") or []
        accepting = cleaned_data.get("accepting_donations")

        if (latitude is None) != (longitude is None):
            self.add_error("longitude", "Enter both coordinates or leave both blank.")
        if accepting:
            if not categories:
                self.add_error(
                    "supported_categories",
                    "Select at least one category before accepting donations.",
                )
            for field_name in (
                "latitude",
                "longitude",
                "max_quantity_per_donation",
                "preferred_quantity_per_donation",
                "pickup_lead_time_minutes",
            ):
                if cleaned_data.get(field_name) is None:
                    self.add_error(
                        field_name,
                        "This field is required while accepting donations.",
                    )

        capacity = cleaned_data.get("max_quantity_per_donation")
        preferred_quantity = cleaned_data.get("preferred_quantity_per_donation")
        if capacity is not None and capacity <= 0:
            self.add_error(
                "max_quantity_per_donation",
                "Enter a quantity greater than zero.",
            )
        if (
            capacity is not None
            and preferred_quantity is not None
            and preferred_quantity > capacity
        ):
            self.add_error(
                "preferred_quantity_per_donation",
                "Preferred quantity cannot exceed maximum capacity.",
            )
        return cleaned_data

    def save(self, commit=True):
        profile = super().save(commit=False)
        profile.supported_categories = list(
            self.cleaned_data.get("supported_categories") or []
        )
        if commit:
            profile.save()
        return profile


class NGORecommendationFilterForm(forms.Form):
    category = forms.ChoiceField(
        required=False,
        choices=(("", "All categories"), *FoodPost.CategoryChoices.choices),
    )
    max_distance_km = forms.DecimalField(
        required=False,
        min_value=Decimal("0.1"),
        decimal_places=1,
        label="Maximum distance (km)",
    )
    quantity_min = forms.IntegerField(required=False, min_value=1, label="Minimum quantity")
    quantity_max = forms.IntegerField(required=False, min_value=1, label="Maximum quantity")
    expiry_within_hours = forms.ChoiceField(
        required=False,
        choices=(
            ("", "Any expiry"),
            ("6", "Within 6 hours"),
            ("12", "Within 12 hours"),
            ("24", "Within 24 hours"),
            ("48", "Within 48 hours"),
        ),
        label="Expiry urgency",
    )

    def __init__(self, *args, max_distance_km, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["max_distance_km"].validators.append(
            MaxValueValidator(Decimal(str(max_distance_km)))
        )

    def clean(self):
        cleaned_data = super().clean()
        minimum = cleaned_data.get("quantity_min")
        maximum = cleaned_data.get("quantity_max")
        if minimum is not None and maximum is not None and minimum > maximum:
            self.add_error("quantity_max", "Maximum quantity must be at least the minimum.")
        return cleaned_data
