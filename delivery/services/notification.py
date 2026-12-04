from abc import ABC, abstractmethod
import logging
import smtplib

from django.conf import settings
from django.core.mail import send_mail
from django.core.exceptions import ImproperlyConfigured


logger = logging.getLogger(__name__)


class BaseNotification(ABC):
    # OOP: ABSTRACTION - BaseNotification cannot be instantiated directly
    def __init__(self, recipient, subject, message):
        self.recipient = recipient
        self.subject = subject
        self.message = message

    @abstractmethod
    def send(self):
        """Subclasses MUST implement send()."""

    def log(self):
        # Never put recipient details, OTPs, or message bodies in application logs.
        logger.info("Email notification sent.")

    def get_preview(self):
        return f"{self.subject}: {self.message[:50]}"


class EmailNotification(BaseNotification):
    # OOP: Inheritance + Polymorphism
    def send(self):
        if (
            settings.EMAIL_BACKEND.endswith(".smtp.EmailBackend")
            and not settings.EMAIL_HOST
        ):
            logger.warning("Email notification skipped: SMTP is not configured.")
            return False
        recipient_list = (
            list(self.recipient)
            if isinstance(self.recipient, (list, tuple, set))
            else [self.recipient]
        )
        try:
            sent_count = send_mail(
                subject=self.subject,
                message=self.message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=recipient_list,
                fail_silently=False,
            )
        except (OSError, smtplib.SMTPException):
            logger.warning("Email notification could not be delivered.")
            return False
        if sent_count:
            self.log()
        return bool(sent_count)


class SMSNotification(BaseNotification):
    def send(self):
        raise ImproperlyConfigured(
            "SMS delivery is unavailable until an SMS provider is configured."
        )


class SystemNotification(BaseNotification):
    def send(self):
        raise ImproperlyConfigured(
            "System notifications are unavailable until a delivery backend is configured."
        )


def notify(recipient, subject, message, method="email"):
    method_map = {
        "email": EmailNotification,
        "sms": SMSNotification,
        "system": SystemNotification,
    }
    notification_class = method_map.get(method.lower())
    if notification_class is None:
        raise ValueError(f"Unsupported notification method: {method}")
    notifier = notification_class(recipient, subject, message)
    return notifier.send()


# OOP CONCEPTS IN THIS FILE:
# 1. ABSTRACTION  - BaseNotification(ABC) with @abstractmethod send()
# 2. INHERITANCE  - All 3 subclasses inherit BaseNotification
# 3. POLYMORPHISM - All have send() but behave differently
# 4. ENCAPSULATION - notify() hides which class is used

