from django import template
from django.utils.crypto import salted_hmac

from notifications.push import public_key

register = template.Library()


@register.simple_tag
def unread_count(user):
    return user.notifications.filter(read_at__isnull=True).count()


@register.inclusion_tag("notifications/push_script.html", takes_context=True)
def push_script(context):
    """Load the notification switch for signed-in people, once the store has a push key."""
    request = context.get("request")
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    return {
        "key": public_key(),
        # Tells this browser whose notifications it receives, without showing the account number.
        "person": salted_hmac("push-person", str(user.pk), algorithm="sha256").hexdigest()[:20],
        "linked": "push_subscription" in request.session,
        "csrf_token": context.get("csrf_token"),
    }
