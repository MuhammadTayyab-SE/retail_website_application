from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from access.models import AttributedModel
from catalog.models import Deal, DealSettings
from catalog.schedule import ScheduledModel, live_window, window_constraint
from checkout.models import Coupon, Order


class Notification(models.Model):
    """One line in a worker's or customer's own list."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    kind = models.CharField(max_length=24)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=300)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        default_permissions = ()
        indexes = [
            models.Index(
                fields=["user"], condition=Q(read_at__isnull=True), name="notification_unread_idx"
            )
        ]


class NotificationPreference(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preference",
    )
    # Alerts a worker switched off. New kinds of alert therefore start switched on.
    muted = models.JSONField(default=list, blank=True)
    # Marketing is only sent to customers who switched it on themselves.
    marketing_email = models.BooleanField(default=False)
    marketing_push = models.BooleanField(default=False)
    marketing_changed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ()


class PushSubscription(models.Model):
    """One browser on one device where a signed-in person allowed notifications."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_subscriptions"
    )
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=100)
    auth = models.CharField(max_length=40)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-pk"]
        default_permissions = ()


class Campaign(ScheduledModel, AttributedModel):
    class Audience(models.TextChoices):
        EVERYONE = "everyone", "Everyone"
        SIGNED_IN = "signed_in", "Signed-in customers"
        GUESTS = "guests", "Visitors who are not signed in"

    title = models.CharField(max_length=80, help_text="The first thing customers read.")
    message = models.CharField(
        max_length=300, help_text="One or two short sentences about the offer."
    )
    coupon = models.ForeignKey(
        Coupon,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="campaigns",
    )
    deal = models.ForeignKey(
        Deal,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="campaigns",
        verbose_name="bundle deal",
    )
    button_label = models.CharField(max_length=30, default="Shop now")
    link = models.CharField(
        "page to open",
        max_length=300,
        default="/shop/",
        validators=[
            RegexValidator(r"^/(?![/\\])[^\s\\]*\Z", "Enter a page of this website, like /shop/.")
        ],
        help_text="A page of this website, like /shop/. Not used with a deal.",
    )
    show_popup = models.BooleanField(
        "pop-up", default=True, help_text="Shown once to each visitor when they open the website."
    )
    audience = models.CharField(
        "who sees the pop-up", max_length=10, choices=Audience, default=Audience.EVERYONE
    )
    send_push = models.BooleanField(
        "browser notification", default=False, help_text="Sent once, when the campaign starts."
    )
    send_email = models.BooleanField(
        "email", default=False, help_text="Sent once, when the campaign starts."
    )
    is_active = models.BooleanField(
        "active", default=True, help_text="Turn off to stop the campaign at once."
    )
    sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    popup_views = models.PositiveIntegerField(default=0, editable=False)
    popup_clicks = models.PositiveIntegerField(default=0, editable=False)
    emails_sent = models.PositiveIntegerField(default=0, editable=False)
    pushes_sent = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            window_constraint("campaign_valid_window"),
            models.CheckConstraint(
                condition=Q(show_popup=True) | Q(send_push=True) | Q(send_email=True),
                name="campaign_has_channel",
            ),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        if not (self.show_popup or self.send_push or self.send_email):
            raise ValidationError("Switch on a pop-up, a browser notification or an email.")

    @classmethod
    def live(cls):
        """Campaigns running now whose coupon and deal can also be used now."""
        now = timezone.now()
        deals = live_window("deal__", now) if DealSettings.is_enabled() else Q(pk__in=[])
        return cls.objects.filter(
            live_window(now=now),
            Q(coupon__isnull=True) | live_window("coupon__", now),
            Q(deal__isnull=True) | deals,
        ).select_related("coupon", "deal")

    @property
    def offer_ends_at(self):
        """When the offer really ends: the earliest end of the campaign, coupon and deal."""
        ends = [item.ends_at for item in (self, self.coupon, self.deal) if item and item.ends_at]
        return min(ends, default=None)

    @property
    def target_url(self):
        return reverse("deal-detail", args=[self.deal.slug]) if self.deal else self.link

    @property
    def state(self):
        """The schedule state, or what else keeps a running campaign from being shown."""
        if self.schedule_state == "Active":
            for item, name in ((self.coupon, "Coupon"), (self.deal, "Deal")):
                if item and not item.is_live:
                    return f"{name} {item.schedule_state.lower()}"
        return self.schedule_state

    def count(self, field, amount=1):
        type(self).objects.filter(pk=self.pk).update(**{field: F(field) + amount})


class OutgoingMessage(models.Model):
    """An email or browser notification that still has to be sent. Deleted once it is."""

    class Channel(models.TextChoices):
        EMAIL = "email", "Email"
        PUSH = "push", "Browser notification"

    channel = models.CharField(max_length=5, choices=Channel)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    email = models.EmailField(blank=True)
    subscription = models.ForeignKey(
        PushSubscription, null=True, blank=True, on_delete=models.CASCADE
    )
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.CASCADE)
    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.CASCADE)
    title = models.CharField(max_length=120)
    body = models.TextField()
    url = models.CharField(max_length=300)
    button_label = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    available_at = models.DateTimeField(default=timezone.now, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["available_at", "pk"]
        default_permissions = ()
