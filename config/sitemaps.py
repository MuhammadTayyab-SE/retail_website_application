from django.contrib.sitemaps import Sitemap
from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.http import require_safe

from catalog.models import Deal, DealSettings, Product
from catalog.storefront_pages import POLICY_PAGES_BY_SLUG


class StorePages(Sitemap):
    def items(self):
        names = (
            "home",
            "shop",
            "category-list",
            "storefront-brands",
            "storefront-about",
            "storefront-contact",
        )
        return [reverse(name) for name in names] + [
            reverse("legal-page", args=[slug]) for slug in POLICY_PAGES_BY_SLUG
        ]

    def location(self, item):
        return item


class ProductPages(Sitemap):
    def items(self):
        return Product.objects.visible().order_by("pk").values_list("pk", flat=True)

    def location(self, item):
        return reverse("product-detail", args=[item])


class DealPages(Sitemap):
    def items(self):
        return Deal.storefront() if DealSettings.is_enabled() else []

    def location(self, item):
        return reverse("deal-detail", args=[item.slug])


SITEMAPS = {"pages": StorePages, "products": ProductPages, "deals": DealPages}


@require_safe
def robots(request):
    private = ("/admin/", "/account/", "/checkout/", "/track-order/")
    lines = ["User-agent: *", *(f"Disallow: {path}" for path in private)]
    lines.append(f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}")
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")
