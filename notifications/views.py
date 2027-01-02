import json

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from access.customer_auth import count_visitor_attempt, email_ready
from access.customer_profile import workspace
from access.customer_views import CUSTOMER_LIST_PAGE_SIZE, account_page, customer_required
from notifications.models import Campaign, Notification, NotificationPreference, PushSubscription
from notifications.push import push_ready, valid_subscription
from notifications.services import (
    STAFF_ALERTS,
    UNSUBSCRIBE_SALT,
    available_alerts,
    popup_campaign,
    preference_for,
    queue_push,
    send_soon,
)

DEVICES_PER_PERSON = 10
ADMIN_PAGE_SIZE = 20
PREFERENCES = ("marketing_email", "marketing_push")


@require_GET
def service_worker(request):
    """The browser only lets a worker at the top address handle the whole website."""
    script = render_to_string(
        "notifications/service-worker.js", {"icon": static("notifications/icon-192.png")}
    )
    response = HttpResponse(script, content_type="text/javascript")
    response["Cache-Control"] = "no-cache"
    return response


@require_GET
def web_manifest(request, admin=False):
    """Lets phones add the website, or the admin, to the Home Screen. iPhones need it for push."""
    start = reverse("admin:index" if admin else "home")
    return JsonResponse(
        {
            "name": "Shera Store Admin" if admin else "Shera Store",
            "short_name": "Shera Admin" if admin else "Shera Store",
            "id": start,
            "start_url": start,
            "scope": start,
            "display": "standalone",
            "background_color": "#ffffff",
            "theme_color": "#087f5b",
            "icons": [
                {
                    "src": static(f"notifications/icon-{size}.png"),
                    "sizes": f"{size}x{size}",
                    "type": "image/png",
                }
                for size in (192, 512)
            ],
        },
        content_type="application/manifest+json",
    )


def posted_subscription(request):
    try:
        data = json.loads(request.body)
        values = (data["endpoint"], data["keys"]["p256dh"], data["keys"]["auth"])
    except (ValueError, KeyError, TypeError):
        return None
    if not all(isinstance(value, str) and len(value) <= 1000 for value in values):
        return None
    return values if valid_subscription(*values) else None


@never_cache
@require_POST
def subscribe(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in first."}, status=403)
    values = posted_subscription(request)
    if not push_ready() or not values:
        return JsonResponse({"error": "This browser cannot receive notifications."}, status=400)
    endpoint, p256dh, auth = values
    subscription, _ = PushSubscription.objects.update_or_create(
        endpoint=endpoint, defaults={"user": request.user, "p256dh": p256dh, "auth": auth}
    )
    extra = request.user.push_subscriptions.exclude(pk=subscription.pk)
    PushSubscription.objects.filter(
        pk__in=list(extra.values_list("pk", flat=True)[DEVICES_PER_PERSON - 1 :])
    ).delete()
    request.session["push_subscription"] = subscription.pk
    return JsonResponse({"ok": True})


@never_cache
@require_POST
def unsubscribe(request):
    linked = request.session.pop("push_subscription", None)
    if request.user.is_authenticated and linked:
        request.user.push_subscriptions.filter(pk=linked).delete()
    return JsonResponse({"ok": True})


@never_cache
@require_POST
def send_test(request):
    if not request.user.is_authenticated or not request.user.is_staff:
        raise PermissionDenied
    queue_push(
        [request.user.pk],
        title="Notifications work",
        body="You will see new orders and stock alerts like this.",
        url=reverse("admin:notifications"),
    )
    send_soon()
    return JsonResponse({"ok": True})


def read_notification(request, pk):
    """Open what a notification is about, and mark it as read."""
    if not request.user.is_authenticated:
        raise Http404
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    if not notification.read_at:
        notification.read_at = timezone.now()
        notification.save(update_fields=("read_at",))
    return redirect(notification.url)


def mark_all_read(user):
    user.notifications.filter(read_at__isnull=True).update(read_at=timezone.now())


@require_http_methods(["GET", "POST"])
def admin_notifications(request, site):
    alerts = available_alerts(request.user)
    if request.method == "POST":
        if request.POST.get("action") == "read":
            mark_all_read(request.user)
        else:
            preference = preference_for(request.user)
            chosen = set(request.POST.getlist("alerts"))
            # Keep choices about alerts this worker's role does not allow at the moment.
            hidden = [kind for kind in preference.muted if kind not in alerts]
            preference.muted = hidden + [kind for kind in alerts if kind not in chosen]
            preference.save(update_fields=("muted",))
            messages.success(request, "Your alerts were saved.")
        return redirect("admin:notifications")
    muted = NotificationPreference.objects.filter(user=request.user).values_list("muted", flat=True)
    muted = next(iter(muted), [])
    return TemplateResponse(
        request,
        "notifications/admin_list.html",
        {
            **site.each_context(request),
            "title": "Notifications",
            "page_obj": Paginator(request.user.notifications.all(), ADMIN_PAGE_SIZE).get_page(
                request.GET.get("page")
            ),
            "alerts": [
                {
                    "kind": kind,
                    "title": STAFF_ALERTS[kind][0],
                    "description": STAFF_ALERTS[kind][1],
                    "on": kind not in muted,
                }
                for kind in alerts
            ],
            "push_ready": push_ready(),
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def customer_notifications(request, profile):
    if request.method == "POST":
        if request.POST.get("action") == "read":
            mark_all_read(request.user)
        else:
            preference = preference_for(request.user)
            for field in PREFERENCES:
                setattr(preference, field, request.POST.get(field) == "on")
            preference.marketing_changed_at = timezone.now()
            preference.save()
            messages.success(request, "Your choices were saved.")
        return redirect("customer:notifications")
    preference = NotificationPreference.objects.filter(user=request.user).first()
    return workspace(
        request,
        "Notifications",
        notification_page=Paginator(
            request.user.notifications.all(), CUSTOMER_LIST_PAGE_SIZE
        ).get_page(request.GET.get("page")),
        preference=preference or NotificationPreference(),
        push_ready=push_ready(),
        email_ready=email_ready(),
    )


@csrf_exempt  # Mail programs send this on the customer's behalf. The signed link is the proof.
@never_cache
@require_http_methods(["GET", "POST"])
def marketing_unsubscribe(request, token):
    try:
        user_id = signing.loads(token, salt=UNSUBSCRIBE_SALT)
    except signing.BadSignature:
        raise Http404 from None
    if request.method == "POST":
        # Only a click stops them, because some mail programs open every link by themselves.
        NotificationPreference.objects.filter(user_id=user_id).update(
            marketing_email=False, marketing_changed_at=timezone.now()
        )
    return render(
        request,
        "notifications/unsubscribe.html",
        {"page_title": "Email offers", "done": request.method == "POST"},
    )


@never_cache
@require_GET
def campaign_popup(request):
    seen = [int(pk) for pk in request.GET.get("seen", "").split(",")[:50] if pk.isdecimal()][:50]
    campaign = popup_campaign(request.user, [pk for pk in seen if pk < 2**63])
    if not campaign:
        return JsonResponse({"campaign": None})
    coupon, deal = campaign.coupon, campaign.deal
    photo = deal.primary_photo if deal else None
    ends_at = campaign.offer_ends_at
    return JsonResponse(
        {
            "now": timezone.now().isoformat(),
            "campaign": {
                "id": campaign.pk,
                "title": campaign.title,
                "message": campaign.message,
                "button": campaign.button_label,
                "url": campaign.target_url,
                "image": reverse("deal-photo", args=[photo.pk]) if photo else "",
                "code": coupon.code if coupon else "",
                "discount": f"{coupon.percent_label} off" if coupon else "",
                "ends_at": ends_at.isoformat() if ends_at else None,
            },
        }
    )


@csrf_exempt  # Visitors without an account have no token, and this only adds to a counter.
@never_cache
@require_POST
def campaign_count(request, pk, event):
    if count_visitor_attempt(request, "campaign-count", 60):
        campaign = Campaign.live().filter(pk=pk, show_popup=True).first()
        if campaign:
            campaign.count("popup_clicks" if event == "click" else "popup_views")
    return HttpResponse(status=204)
