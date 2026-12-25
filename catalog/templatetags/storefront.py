from random import Random

from django import template
from django.utils import timezone

from catalog.models import StorefrontSettings
from catalog.storefront_pages import POLICY_PAGES
from catalog.views import storefront_categories

register = template.Library()


@register.inclusion_tag("catalog/storefront/footer.html", takes_context=True)
def storefront_footer(context):
    storefront = context.get("storefront")
    categories = context.get("footer_categories")
    if context.get("request") is not None:
        if storefront is None:
            storefront = StorefrontSettings.get_settings()
        if categories is None:
            categories = storefront_categories()
    categories = sorted((entry["category"] for entry in categories or ()), key=lambda cat: cat.pk)
    # Keep links consistent across storefront pages while rotating them each day.
    quick_links = Random(timezone.localdate().isoformat()).sample(
        categories, min(6, len(categories))
    )
    return {
        "storefront": storefront,
        "policy_pages": POLICY_PAGES,
        "quick_links": quick_links,
        "social_links": (
            ("Facebook", "fa-facebook-f", getattr(storefront, "facebook_url", "")),
            ("X", "fa-x-twitter", getattr(storefront, "x_url", "")),
            ("Pinterest", "fa-pinterest-p", getattr(storefront, "pinterest_url", "")),
            ("Instagram", "fa-instagram", getattr(storefront, "instagram_url", "")),
            ("TikTok", "fa-tiktok", getattr(storefront, "tiktok_url", "")),
        ),
    }
