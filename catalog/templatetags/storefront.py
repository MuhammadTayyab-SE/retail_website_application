from django import template

from catalog.models import StorefrontSettings
from catalog.storefront_pages import POLICY_PAGES

register = template.Library()


@register.inclusion_tag("catalog/storefront/footer.html", takes_context=True)
def storefront_footer(context):
    storefront = context.get("storefront")
    if storefront is None and context.get("request") is not None:
        storefront = StorefrontSettings.get_settings()
    return {
        "storefront": storefront,
        "policy_pages": POLICY_PAGES,
        "quick_links": (
            "Smartphones",
            "Headphones",
            "Laptop & Tablet",
            "Monitors",
            "Printers",
            "Gadgets",
        ),
    }
