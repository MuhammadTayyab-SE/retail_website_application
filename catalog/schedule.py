"""Start and end times shared by deals, coupons and campaigns.

Nothing switches an offer off in the database. Every place that shows or sells one compares the
times with the clock, so an offer ends at the exact moment even if no scheduled job runs.
"""

from django import forms
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


def live_window(prefix="", now=None):
    """Match records that are switched on and between their start and end times."""
    now = now or timezone.now()
    return (
        Q(**{f"{prefix}is_active": True})
        & (Q(**{f"{prefix}starts_at__isnull": True}) | Q(**{f"{prefix}starts_at__lte": now}))
        & (Q(**{f"{prefix}ends_at__isnull": True}) | Q(**{f"{prefix}ends_at__gt": now}))
    )


def window_constraint(name):
    return models.CheckConstraint(
        condition=Q(starts_at__isnull=True)
        | Q(ends_at__isnull=True)
        | Q(ends_at__gt=models.F("starts_at")),
        name=name,
    )


class ScheduledModel(models.Model):
    """An offer with an is_active switch and optional start and end times."""

    starts_at = models.DateTimeField("starts", null=True, blank=True)
    ends_at = models.DateTimeField("ends", null=True, blank=True)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.starts_at >= self.ends_at:
            raise ValidationError({"ends_at": "The end time must be after the start time."})

    @property
    def has_ended(self):
        return bool(self.ends_at and self.ends_at <= timezone.now())

    @property
    def schedule_state(self):
        if not self.is_active:
            return "Inactive"
        if self.has_ended:
            return "Ended"
        if self.starts_at and self.starts_at > timezone.now():
            return "Scheduled"
        return "Active"

    @property
    def is_live(self):
        return self.schedule_state == "Active"


class ScheduleField(forms.DateTimeField):
    widget = forms.DateTimeInput

    def __init__(self, label, help_text):
        super().__init__(
            label=label,
            help_text=help_text,
            required=False,
            widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            error_messages={"invalid": "Enter a date and a time."},
        )


class ScheduleForm(forms.ModelForm):
    starts_at = ScheduleField("Starts", "Pakistan time. Leave blank to start right away.")
    ends_at = ScheduleField("Ends", "Pakistan time. It stops by itself. Leave blank for no end.")
