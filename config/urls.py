from django.contrib.sitemaps.views import sitemap
from django.http import JsonResponse
from django.urls import include, path
from django.views.decorators.http import require_safe

from access.phone_views import validate_contact_phone
from catalog.banner_media import public_banner_image
from catalog.product_views import product_detail, similar_products
from catalog.shop_views import shop
from catalog.views import (
    catalog_view,
    catalogue_redirect,
    category_list,
    category_photo,
    deal_banner,
    deal_detail,
    deals,
    home02,
    homepage_category_section,
    legal_page,
    product_list,
    product_photo,
    public_brand_logo,
    public_category_photo,
    public_deal_photo,
    public_product_photo,
    storefront_directory,
)
from checkout import customer_lists, order_access
from checkout import views as checkout_views
from config.admin import site
from config.sitemaps import SITEMAPS, robots
from notifications import views as notification_views


@require_safe
def health(request):
    """Process liveness only: deliberately independent of database availability."""
    response = JsonResponse({"status": "ok"})
    response["Cache-Control"] = "no-store"
    return response


urlpatterns = [
    path("", home02, name="home"),
    path("home/categories/<int:pk>/", homepage_category_section, name="homepage-category-section"),
    path(
        "banners/<int:pk>/<str:device>/<str:version>/", public_banner_image, name="banner-artwork"
    ),
    path("shop/", shop, name="shop"),
    path("brands/logos/<int:pk>/", public_brand_logo, name="public-brand-logo"),
    path("brands/", storefront_directory, {"page_title": "Brands"}, name="storefront-brands"),
    path("about-us/", storefront_directory, {"page_title": "About Us"}, name="storefront-about"),
    path("contact/", storefront_directory, {"page_title": "Contact Us"}, name="storefront-contact"),
    path("wishlist/", customer_lists.storefront_wishlist, name="storefront-wishlist"),
    path("wishlist/products/", customer_lists.wishlist_products, name="wishlist-products"),
    path("account/", include("access.customer_urls")),
    path("deals/banner/image/", deal_banner, name="deal-banner"),
    path("deals/", deals, name="deals"),
    path("deals/<slug:slug>/", deal_detail, name="deal-detail"),
    path("deals/photos/<int:pk>/", public_deal_photo, name="deal-photo"),
    path("track-order/", order_access.track_order, name="track-order"),
    path(
        "track-order/confirm/<str:token>/",
        order_access.confirm_order_access,
        name="confirm-order-access",
    ),
    path("checkout/", checkout_views.checkout_page, name="checkout"),
    path("checkout/draft/", checkout_views.checkout_draft, name="checkout-draft"),
    path("checkout/quote/", checkout_views.checkout_quote, name="checkout-quote"),
    path("checkout/review/", checkout_views.checkout_review, name="checkout-review"),
    path("checkout/place/", checkout_views.checkout_place, name="checkout-place"),
    path("contact-phone/validate/", validate_contact_phone, name="validate-contact-phone"),
    path(
        "checkout/orders/<uuid:public_id>/receipt.pdf",
        checkout_views.download_receipt,
        name="checkout-receipt",
    ),
    path(
        "checkout/orders/<uuid:public_id>/",
        checkout_views.confirmation,
        name="checkout-confirmation",
    ),
    path("shop/product/<int:pk>/", product_detail, name="product-detail"),
    path("shop/product/<int:pk>/similar/", similar_products, name="similar-products"),
    path("catalogue/", catalogue_redirect, name="storefront-catalogue"),
    path("categories/photos/<int:pk>/", public_category_photo, name="public-category-photo"),
    path("robots.txt", robots, name="robots"),
    path("sitemap.xml", sitemap, {"sitemaps": SITEMAPS}, name="sitemap"),
    path("health/", health, name="health"),
    path("service-worker.js", notification_views.service_worker, name="service-worker"),
    path("site.webmanifest", notification_views.web_manifest, name="web-manifest"),
    path(
        "admin/site.webmanifest",
        notification_views.web_manifest,
        {"admin": True},
        name="admin-web-manifest",
    ),
    path("notifications/on/", notification_views.subscribe, name="push-subscribe"),
    path("notifications/off/", notification_views.unsubscribe, name="push-unsubscribe"),
    path("notifications/test/", notification_views.send_test, name="push-test"),
    path("notifications/<int:pk>/", notification_views.read_notification, name="read-notification"),
    path(
        "notifications/stop-offers/<str:token>/",
        notification_views.marketing_unsubscribe,
        name="marketing-unsubscribe",
    ),
    path("campaigns/popup/", notification_views.campaign_popup, name="campaign-popup"),
    path(
        "campaigns/<int:pk>/seen/",
        notification_views.campaign_count,
        {"event": "view"},
        name="campaign-seen",
    ),
    path(
        "campaigns/<int:pk>/opened/",
        notification_views.campaign_count,
        {"event": "click"},
        name="campaign-opened",
    ),
    path("admin/category-photo/<int:pk>/", category_photo, name="category-photo"),
    path("admin/product-photo/<int:pk>/", product_photo, name="product-photo"),
    path("admin/catalog/view/", catalog_view, name="catalog-view"),
    path("admin/", site.urls),
    path("categories/", category_list, name="category-list"),
    path("products/", product_list, name="product-list"),
    path("products/photos/<int:pk>/", public_product_photo, name="public-product-photo"),
    path("policies/<slug:slug>/", legal_page, name="legal-page"),
]
