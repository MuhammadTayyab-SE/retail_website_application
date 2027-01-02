from django.contrib.auth.signals import user_logged_out
from django.dispatch import receiver

from notifications.models import PushSubscription


@receiver(user_logged_out)
def stop_notifications_here(sender, request, user, **kwargs):
    """A shared computer must not show one person's orders after they signed out."""
    linked = request.session.get("push_subscription") if hasattr(request, "session") else None
    if linked and user:
        PushSubscription.objects.filter(pk=linked, user=user).delete()
