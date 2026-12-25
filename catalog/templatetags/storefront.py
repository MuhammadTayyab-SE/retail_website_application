from django import template

from catalog.models import StorefrontSettings
from catalog.storefront_pages import POLICY_PAGES

register = template.Library()


@register.inclusion_tag("catalog/storefront/footer.html", takes_context=True)
def storefront_footer(context):
    storefront = context.get("storefront")
    if storefront is None and context.get("request") is not None:
        storefront = StorefrontSettings.get_settings()
    support_slugs = {"delivery-terms", "returns-and-exchanges"}
    return {
        "storefront": storefront,
        "policy_pages": [page for page in POLICY_PAGES if page["slug"] not in support_slugs],
        "support_pages": [page for page in POLICY_PAGES if page["slug"] in support_slugs],
    }
