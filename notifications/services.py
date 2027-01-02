"""Decide who is told about what, save it, and send it after the change is committed."""

import logging
from datetime import timedelta
from smtplib import SMTPException
from time import monotonic

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from access.customer_auth import customers, deliver_soon, email_ready
from checkout.models import Order
from notifications.models import (
    Campaign,
    Notification,
    NotificationPreference,
    OutgoingMessage,
    PushSubscription,
)
from notifications.push import GONE, SENT, push_ready, send_push

logger = logging.getLogger(__name__)
Channel = OutgoingMessage.Channel
MAX_ATTEMPTS = 5
# News about an order is useless a day later, for example after email was down.
STALE_AFTER = timedelta(hours=24)
SEND_SECONDS = 50
UNSUBSCRIBE_SALT = "marketing-unsubscribe"

# kind: (title, what it means, permissions of which one is enough). No permission: owners only.
STAFF_ALERTS = {
    "new_order": (
        "New orders",
        "A customer placed an order.",
        ("checkout.view_order", "checkout.change_order"),
    ),
    "order_cancelled": (
        "Orders cancelled by customers",
        "A customer cancelled an order before it was sent.",
        ("checkout.view_order", "checkout.change_order"),
    ),
    "out_of_stock": (
        "Out of stock",
        "The last item of a product was sold or removed.",
        ("catalog.view_inventorybalance", "catalog.adjust_variant_stock", "catalog.view_product"),
    ),
    "low_stock": (
        "Running low",
        "A product reached the low-stock level you set.",
        ("catalog.view_inventorybalance", "catalog.adjust_variant_stock", "catalog.view_product"),
    ),
    "email_failed": (
        "Emails that could not be sent",
        "Customers may be waiting for a code or an order update. At most one alert an hour.",
        ("access.change_customerauthsettings",),
    ),
    "sign_in_blocked": (
        "Repeated wrong admin passwords",
        "Someone used up the allowed password guesses. At most one alert an hour.",
        (),
    ),
}

ORDER_NEWS = {
    "placed": ("We received your order", "Thank you. We will confirm it shortly."),
    "delivery_review": ("We are checking your address", "We will confirm your order shortly."),
    "confirmed": ("Your order is confirmed", "We will start preparing it soon."),
    "processing": ("Your order is being prepared", "We are packing your items now."),
    "ready_for_dispatch": ("Your order is packed", "It will leave the store soon."),
    "shipped": ("Your order is on its way", "Please keep your phone nearby for the delivery."),
    "ready_for_pickup": ("Your order is ready for pickup", "You can collect it from the store."),
    "delivered": ("Your order was delivered", "Thank you for shopping with us."),
    "collected": ("Your order was picked up", "Thank you for shopping with us."),
    "complete": ("Your order is complete", "Thank you for shopping with us."),
    "cancelled": ("Your order was cancelled", "Contact the store if you did not expect this."),
    "rejected": ("We could not accept your order", "Please contact the store for details."),
    "returned": ("Your order was returned", "Please contact the store if you have questions."),
    "failed": ("We could not deliver your order", "The store will contact you to try again."),
    "pickup_failed": (
        "Your order was not picked up",
        "Please contact the store to arrange a new time.",
    ),
}


def available_alerts(user):
    """The alerts this worker's role allows."""
    return [
        kind
        for kind, (_, _, permissions) in STAFF_ALERTS.items()
        if user.is_superuser or any(user.has_perm(name) for name in permissions)
    ]


def staff_for(kind):
    allowed = Q(is_superuser=True)
    for permission in STAFF_ALERTS[kind][2]:
        app, codename = permission.split(".")
        allowed |= Q(
            workerprofile__role__permissions__content_type__app_label=app,
            workerprofile__role__permissions__codename=codename,
        )
    users = (
        get_user_model()
        .objects.filter(allowed, is_active=True, is_staff=True)
        .select_related("notification_preference")
        .distinct()
    )
    return [
        user
        for user in users
        if kind not in getattr(getattr(user, "notification_preference", None), "muted", ())
    ]


def queue_push(user_ids, *, title, body, url, **links):
    if not push_ready():
        return
    OutgoingMessage.objects.bulk_create(
        OutgoingMessage(
            channel=Channel.PUSH,
            user_id=subscription.user_id,
            subscription=subscription,
            title=title,
            body=body,
            url=url,
            **links,
        )
        for subscription in PushSubscription.objects.filter(user_id__in=user_ids)
    )


def send_soon():
    deliver_soon(deliver_messages, None)


@transaction.atomic
def notify_staff(kind, title, body, url, *, once_an_hour=False):
    if once_an_hour and (
        Notification.objects.filter(
            kind=kind, created_at__gt=timezone.now() - timedelta(hours=1)
        ).exists()
    ):
        return
    users = staff_for(kind)
    if not users:
        return
    title, body = title[:120], body[:300]
    Notification.objects.bulk_create(
        Notification(user=user, kind=kind, title=title, body=body, url=url) for user in users
    )
    queue_push([user.pk for user in users], title=title, body=body, url=url)
    send_soon()


def customer_name(order):
    name = f"{order.contact.get('first_name', '')} {order.contact.get('last_name', '')}"
    return name.strip() or "A customer"


def order_placed(order):
    notify_staff(
        "new_order",
        f"New order {order.number}",
        f"{customer_name(order)}, PKR {order.total:,.2f}, "
        f"{'store pickup' if order.delivery_method == 'pickup' else 'delivery'}",
        reverse("admin:order-detail", args=[order.public_id]),
    )
    order_changed(order)


def order_cancelled_by_customer(order):
    notify_staff(
        "order_cancelled",
        f"Order {order.number} was cancelled",
        f"{customer_name(order)} cancelled it. The stock was put back.",
        reverse("admin:order-detail", args=[order.public_id]),
    )
    order_changed(order)


@transaction.atomic
def order_changed(order):
    """Tell the customer where their order is, by email and on the devices they chose."""
    title, body = ORDER_NEWS.get(order.status, ("Your order was updated", ""))
    owned = order.user_id is not None
    url = reverse("customer:order-detail", args=[order.public_id]) if owned else "/track-order/"
    if owned:
        Notification.objects.create(
            user_id=order.user_id,
            kind="order",
            title=title,
            body=f"{order.number}. {body}",
            url=url,
        )
        queue_push([order.user_id], title=title, body=f"{order.number}. {body}", url=url)
    email = order.contact.get("email")
    if email and email_ready():
        OutgoingMessage.objects.create(
            channel=Channel.EMAIL,
            user_id=order.user_id,
            email=email,
            order=order,
            title=title,
            body=body,
            url=url,
            button_label="View your order" if owned else "Track your order",
        )
    send_soon()


def stock_changed(variant, before, balance):
    """Alert only when a product crosses a limit, not again on every later sale."""
    if not variant.is_active or not variant.product.is_active:
        return
    after, limit = balance.available, balance.low_stock_threshold
    name = f"{balance.product_name} ({balance.variant_label}, {balance.sku})"
    url = reverse("admin:catalog_stock_history", args=[variant.pk])
    if before > 0 >= after:
        notify_staff("out_of_stock", "Out of stock", f"{name} is sold out.", url)
    elif before > limit >= after > 0:
        amount = f"{after / 1000:g} kg" if balance.inventory_unit == "g" else f"{after:g}"
        notify_staff("low_stock", "Running low", f"{name}: {amount} left.", url)


def email_failed():
    notify_staff(
        "email_failed",
        "An email could not be sent",
        "We will try again. If this continues, check the email settings on the server.",
        reverse("admin:notifications"),
        once_an_hour=True,
    )


def sign_in_blocked():
    notify_staff(
        "sign_in_blocked",
        "Repeated wrong admin passwords",
        "Someone used up the allowed password guesses. They must wait 15 minutes. "
        "If it was not you or a worker, choose a stronger password.",
        reverse("admin:access_auditevent_changelist"),
        once_an_hour=True,
    )


def marketing_customers(field):
    """Customers who agreed to offers on this channel and can still sign in."""
    return customers().filter(
        email_verified_at__isnull=False, **{f"user__notification_preference__{field}": True}
    )


def start_campaigns():
    """Queue the emails and notifications of campaigns that have started, once each."""
    started = False
    while True:
        with transaction.atomic():
            campaign = (
                Campaign.live()
                .filter(Q(send_push=True) | Q(send_email=True), sent_at__isnull=True)
                .select_for_update(skip_locked=True, of=("self",))
                .order_by("pk")
                .first()
            )
            if not campaign:
                return started
            started = True
            text = {"title": campaign.title, "body": campaign.message, "url": campaign.target_url}
            if campaign.send_email and email_ready():
                OutgoingMessage.objects.bulk_create(
                    (
                        OutgoingMessage(
                            channel=Channel.EMAIL,
                            user_id=user_id,
                            email=email,
                            campaign=campaign,
                            button_label=campaign.button_label,
                            **text,
                        )
                        for user_id, email in marketing_customers("marketing_email").values_list(
                            "user_id", "email"
                        )
                    ),
                    batch_size=500,
                )
            if campaign.send_push:
                people = list(
                    marketing_customers("marketing_push").values_list("user_id", flat=True)
                )
                queue_push(people, campaign=campaign, **text)
            Campaign.objects.filter(pk=campaign.pk).update(sent_at=timezone.now())


def still_wanted(message):
    if not message.campaign_id:
        return message.created_at > timezone.now() - STALE_AFTER
    field = "marketing_email" if message.channel == Channel.EMAIL else "marketing_push"
    return (
        Campaign.live().filter(pk=message.campaign_id).exists()
        and marketing_customers(field).filter(user_id=message.user_id).exists()
    )


def unsubscribe_url(user_id):
    token = signing.dumps(user_id, salt=UNSUBSCRIBE_SALT)
    return settings.CUSTOMER_ACCOUNT_ORIGIN + reverse("marketing-unsubscribe", args=[token])


def send_email(message):
    campaign, order = message.campaign, message.order
    stop_url = unsubscribe_url(message.user_id) if campaign else ""
    context = {
        "message": message,
        "campaign": campaign,
        "order": order,
        "lines": list(order.items.all()) if order else [],
        "button_url": f"{settings.CUSTOMER_ACCOUNT_ORIGIN}{message.url}",
        "unsubscribe_url": stop_url,
    }
    subject = f"{message.title} ({order.number})" if order else message.title
    email = EmailMultiAlternatives(
        subject,
        render_to_string("notifications/email.txt", context),
        settings.DEFAULT_FROM_EMAIL,
        [message.email],
        headers={
            "List-Unsubscribe": f"<{stop_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
        if stop_url
        else {},
    )
    email.attach_alternative(render_to_string("notifications/email.html", context), "text/html")
    try:
        return bool(email.send())
    except (OSError, SMTPException):
        logger.warning("A notification email could not be sent.")
        return False


def deliver_message():
    """Send the next waiting message. Return whether there was one."""
    with transaction.atomic():
        message = (
            OutgoingMessage.objects.filter(available_at__lte=timezone.now())
            .select_for_update(skip_locked=True, of=("self",))
            .select_related("subscription", "campaign__coupon", "campaign__deal", "order")
            .first()
        )
        if message is None:
            return False
        if not still_wanted(message):
            message.delete()
            return True
        if message.channel == Channel.EMAIL:
            sent = send_email(message)
            if not sent:
                email_failed()
        else:
            result = send_push(
                message.subscription,
                {"title": message.title, "body": message.body, "url": message.url},
            )
            if result == GONE:
                message.subscription.delete()
                return True
            sent = result == SENT
        if sent and message.campaign_id:
            message.campaign.count(
                "emails_sent" if message.channel == Channel.EMAIL else "pushes_sent"
            )
        if sent or message.attempts + 1 >= MAX_ATTEMPTS:
            message.delete()
        else:
            message.attempts += 1
            message.available_at = timezone.now() + timedelta(minutes=2**message.attempts)
            message.save(update_fields=("attempts", "available_at"))
    return True


def deliver_messages(_=None):
    """Start due campaigns and send what is waiting, for a little under a minute."""
    start_campaigns()
    stop_at = monotonic() + SEND_SECONDS
    count = 0
    while monotonic() < stop_at and deliver_message():
        count += 1
    return count


def popup_campaign(user, seen):
    """The newest pop-up this visitor has not seen and whose coupon they can still use."""
    audience = Campaign.Audience
    signed_in = user.is_authenticated and not user.is_staff
    campaigns = (
        Campaign.live()
        .filter(
            show_popup=True,
            audience__in=(audience.EVERYONE, audience.SIGNED_IN if signed_in else audience.GUESTS),
        )
        .exclude(pk__in=seen)
    )
    for campaign in campaigns:
        coupon = campaign.coupon
        if coupon:
            uses = Order.objects.coupon_uses().filter(coupon_snapshot__code=coupon.code)
            if coupon.usage_limit and uses.count() >= coupon.usage_limit:
                continue
            if (
                signed_in
                and coupon.customer_limit
                and uses.filter(user=user).count() >= coupon.customer_limit
            ):
                continue
        return campaign
    return None


def preference_for(user):
    return NotificationPreference.objects.get_or_create(user=user)[0]
