from django.core.exceptions import ValidationError


MAX_IMAGE_UPLOAD_SIZE_BYTES = 5 * 1024 * 1024


def validate_image_upload_size(upload):
    if upload.size > MAX_IMAGE_UPLOAD_SIZE_BYTES:
        raise ValidationError("Image uploads must be 5 MB or smaller.")
