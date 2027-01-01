from random import Random

from django import template
from django.utils import timezone

from catalog.models import StorefrontSettings
from catalog.storefront_pages import POLICY_PAGES
from catalog.views import storefront_categories

register = template.Library()


def storefront_settings(context):
    settings = context.get("storefront")
    request = context.get("request")
    if settings is None and request is not None:
        if not hasattr(request, "_storefront_settings"):
            request._storefront_settings = StorefrontSettings.get_settings()
        return request._storefront_settings
    return settings


def storefront_category_entries(context):
    entries = context.get("footer_categories")
    request = context.get("request")
    if entries is None and request is not None:
        if not hasattr(request, "_storefront_category_entries"):
            request._storefront_category_entries = storefront_categories()
        return request._storefront_category_entries
    return entries or ()


@register.simple_tag(takes_context=True)
def storefront_header_categories(context):
    if "homepage_categories" in context:
        return context["homepage_categories"]
    return [
        entry
        for entry in storefront_category_entries(context)
        if entry["category"].parent_id is None
    ]


@register.inclusion_tag("catalog/storefront/utility-bar.html", takes_context=True)
def storefront_utility(context):
    return {"storefront": storefront_settings(context)}


@register.inclusion_tag("catalog/storefront/utility-links.html", takes_context=True)
def storefront_utility_links(context):
    return {"storefront": storefront_settings(context)}


@register.inclusion_tag("catalog/storefront/footer.html", takes_context=True)
def storefront_footer(context):
    storefront = storefront_settings(context)
    ordered = [entry["category"] for entry in storefront_category_entries(context)]
    categories = sorted(ordered, key=lambda category: category.pk)
    # Keep links consistent across storefront pages while rotating them each day.
    quick_links = Random(timezone.localdate().isoformat()).sample(
        categories, min(6, len(categories))
    )
    quick_links.sort(key=ordered.index)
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
