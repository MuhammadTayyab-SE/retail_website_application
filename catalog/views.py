from urllib.parse import urlsplit

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
    Window,
    prefetch_related_objects,
)
from django.db.models.functions import Lower, RowNumber
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.views.decorators.http import require_safe

from catalog.banner_placements import CATEGORY_RAIL
from catalog.banners import resolve_banners
from catalog.inventory import VARIANTS_WITH_STOCK
from catalog.models import (
    Brand,
    Category,
    Deal,
    DealPhoto,
    DealSettings,
    HomepageNews,
    HomepageNewsSettings,
    Product,
    ProductPhoto,
    StorefrontSettings,
)
from catalog.storefront_pages import POLICY_PAGES_BY_SLUG, policy_html
from checkout.fulfilment import NOT_SOLD_STATUSES
from checkout.models import DeliveryPolicy, OrderItem
from config.admin import site
from config.admin_lists import list_filter

HOMEPAGE_CAROUSEL_SIZE = 24
HOMEPAGE_CATEGORY_ROW_SIZE = 12
DIRECTORY_PAGE_SIZE = 20


def deal_navigation(request):
    from django.utils.functional import SimpleLazyObject

    def label():
        if not Deal.objects.filter(is_active=True, show_on_homepage=True).exists():
            return ""
        settings = DealSettings.objects.filter(pk=1).first() or DealSettings()
        return settings.navigation_label if settings.enabled else ""

    return {
        "deal_navigation_label": SimpleLazyObject(label),
        "delivery_policy": SimpleLazyObject(lambda: DeliveryPolicy.objects.filter(pk=1).first()),
    }


def deal_banner_link(request, destination):
    # A deal can be switched off after the banner is set up, so fall back to all deals.
    link = urlsplit(destination)
    if link.netloc not in ("", request.get_host()):
        return destination
    try:
        match = resolve(link.path)
    except Resolver404:
        return destination
    if (
        match.url_name == "deal-detail"
        and not Deal.objects.filter(is_active=True, slug=match.kwargs["slug"]).exists()
    ):
        return reverse("shop") + "?deals=1"
    return destination


@require_safe
def home02(request):
    """Keep the captured layout while supplying the live homepage collections."""
    deal_settings = None
    deals = []
    if Deal.objects.filter(is_active=True, show_on_homepage=True).exists():
        deal_settings = DealSettings.objects.filter(pk=1).first() or DealSettings()
    if deal_settings and deal_settings.enabled:
        eligible = (
            Deal.storefront()
            .filter(show_on_homepage=True)
            .order_by(
                Case(When(pk=deal_settings.featured_deal_id, then=0), default=1),
                "display_order",
                "name",
                "pk",
            )
        )
        deals = list(eligible[: deal_settings.maximum_displayed_deals])
    featured_deal = deals[0] if deals else None
    categories = storefront_categories()
    category_ids = {entry["category"].pk for entry in categories}
    top_categories = [entry for entry in categories if entry["category"].parent_id is None]
    parent_category_ids = {
        entry["category"].pk
        for entry in categories
        if entry["category"].is_parent_category or entry["category"].is_used_as_parent
    }
    product_categories = [
        entry for entry in categories if entry["category"].pk not in parent_category_ids
    ]
    root_categories = {}
    for entry in categories:
        category = entry["category"]
        root_categories[category.pk] = (
            root_categories[category.parent_id] if category.parent_id else category
        )
    catalog_products = Product.objects.visible(category_ids=category_ids).select_related("category")
    counts = {
        row["category_id"]: row["total"]
        for row in catalog_products.order_by()
        .values("category_id")
        .annotate(total=Count("pk", distinct=True))
    }
    for entry in reversed(categories):
        category = entry["category"]
        count = counts.get(category.pk, 0)
        entry["product_count"] = count
        if category.parent_id:
            counts[category.parent_id] = counts.get(category.parent_id, 0) + count
    # Populated categories fill the six cards first; the chosen cards keep the admin order.
    chosen_ids = {
        entry["category"].pk
        for entry in sorted(product_categories, key=lambda entry: not entry["product_count"])[:6]
    }
    top_category_cards = [
        entry for entry in product_categories if entry["category"].pk in chosen_ids
    ]
    query = request.GET.get("q", "").replace("\x00", "").strip()[:200]
    selected = request.GET.get("category", "").strip()
    selected_id = (
        int(selected) if selected.isascii() and selected.isdigit() and len(selected) < 19 else None
    )
    selected_category = next(
        (entry["category"] for entry in categories if entry["category"].pk == selected_id), None
    )
    products = catalog_products
    if query:
        products = products.filter(Q(name__icontains=query) | Q(variants__sku__icontains=query))
    if selected:
        if selected_category:
            products = products.filter(
                category_id__in=storefront_category_scope(categories, selected_category.pk)
            )
        else:
            products = products.none()
    page = Paginator(products, HOMEPAGE_CAROUSEL_SIZE).get_page(request.GET.get("page"))
    featured = list(page)
    trending = list(products.order_by(F("created_at").desc(nulls_last=True), "-pk")[:6])
    sale_products = list(products.with_selling_price().filter(display_on_sale=True)[:7])
    best_selling_products = list(
        products.with_selling_stock()
        .annotate(
            times_sold=Subquery(
                OrderItem.objects.filter(product=OuterRef("pk"))
                .exclude(order__status__in=NOT_SOLD_STATUSES)
                .order_by()
                .values("product")
                .annotate(total=Count("order", distinct=True))
                .values("total")
            )
        )
        .filter(times_sold__gt=0, selling_stock__gt=0)
        .order_by("-times_sold", "name", "pk")[:5]
    )
    banners = {
        key.replace(".", "_"): cards
        for key, cards in resolve_banners(categories, known_products=any(counts.values())).items()
    }
    more_products = list(products.order_by("?")[:5])
    prefetch_related_objects(
        [
            *featured,
            *trending,
            *sale_products,
            *best_selling_products,
            *more_products,
        ],
        VARIANTS_WITH_STOCK,
    )
    for product in [
        *featured,
        *trending,
        *sale_products,
        *more_products,
    ]:
        product.homepage_category = root_categories[product.category_id]
    context = {
        "deal_settings": deal_settings,
        "deal_banner_link": (
            deal_banner_link(request, deal_settings.banner_destination) if deals else ""
        ),
        "deal_navigation_label": deal_settings.navigation_label if deals else "",
        "homepage_deals": deals,
        "featured_deal": featured_deal,
        "homepage_categories": top_categories,
        "footer_categories": categories,
        "homepage_top_categories": top_category_cards,
        "homepage_departments": [
            entry for entry in top_categories if entry["category"].pk in parent_category_ids
        ],
        "featured_products": featured,
        "homepage_category_section_urls": (
            [
                reverse("homepage-category-section", args=[entry["category"].pk])
                for entry in top_categories
                if entry["product_count"]
            ]
            if not (query or selected)
            else []
        ),
        "trending_products": trending,
        "homepage_sale_products": sale_products,
        "best_selling_products": best_selling_products,
        "banners": banners,
        "homepage_news": HomepageNews.objects.filter(
            ~Exists(HomepageNewsSettings.objects.filter(pk=1, enabled=False)), is_active=True
        ).values_list("text", flat=True),
        "homepage_more_products": more_products,
        "page_obj": page,
        "query": query,
        "selected": selected,
        "selected_category": selected_category,
        "invalid_category": bool(selected and not selected_category),
    }
    return render(request, "catalog/home02/home.html", context)


@require_safe
def deals(request):
    return redirect(reverse("shop") + "?deals=1")


@require_safe
def deal_detail(request, slug):
    settings = DealSettings.objects.filter(pk=1).first() or DealSettings()
    if not settings.enabled:
        raise Http404
    deal = get_object_or_404(Deal.storefront(), slug=slug)
    return render(
        request,
        "catalog/deal_detail.html",
        {
            "deal_settings": settings,
            "deal": deal,
            "homepage_categories": [
                entry for entry in storefront_categories() if entry["category"].parent_id is None
            ],
        },
    )


@require_safe
def public_deal_photo(request, pk):
    photo = get_object_or_404(DealPhoto, pk=pk)
    if not DealSettings.is_enabled() or not photo.deal.is_active:
        raise Http404
    return deal_image_response(photo.image)


@require_safe
def deal_banner(request):
    settings = get_object_or_404(DealSettings, pk=1, enabled=True)
    if not settings.vertical_banner:
        raise Http404
    return deal_image_response(settings.vertical_banner)


def deal_image_response(image):
    try:
        extension = image.name.rsplit(".", 1)[-1].lower()
        content_type = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(
            extension
        )
        if not content_type:
            raise Http404
        response = FileResponse(image.open("rb"), content_type=content_type)
    except FileNotFoundError as exc:
        raise Http404 from exc
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@require_safe
def homepage_category_section(request, pk):
    categories = storefront_categories()
    category = next(
        (
            entry["category"]
            for entry in categories
            if entry["category"].pk == pk and entry["category"].parent_id is None
        ),
        None,
    )
    if category is None:
        raise Http404
    rows = homepage_category_rows(categories, category)
    if not rows:
        return HttpResponse(status=204)
    banners = resolve_banners(categories, category_id=category.pk, known_products=True)
    return render(
        request,
        "catalog/home02/dynamic/category-section.html",
        {
            "category": category,
            "rows": rows,
            "category_banners": banners.get(CATEGORY_RAIL),
        },
    )


def homepage_category_rows(categories, root):
    """Return one bounded product row per populated direct child of a root category."""
    # Deeper categories join their direct child's row; the root's own products come last.
    row_ids = {root.pk: root.pk}
    rows = {}
    for entry in categories:
        category = entry["category"]
        if category.parent_id == root.pk:
            row_ids[category.pk] = category.pk
            rows[category.pk] = {"category": category, "products": []}
        elif category.parent_id in row_ids:
            row_ids[category.pk] = row_ids[category.parent_id]
    rows[root.pk] = {"category": root, "products": []}
    # The subquery keeps the variant join from numbering a product more than once.
    products = (
        Product.objects.filter(
            pk__in=Product.objects.visible(category_ids=row_ids).order_by().values("pk")
        )
        .annotate(
            row_id=Case(
                *[When(category_id=pk, then=Value(row_id)) for pk, row_id in row_ids.items()],
                output_field=IntegerField(),
            )
        )
        .annotate(
            row_position=Window(
                RowNumber(), partition_by=F("row_id"), order_by=[F("name").asc(), F("pk").asc()]
            )
        )
        .filter(row_position__lte=HOMEPAGE_CATEGORY_ROW_SIZE)
        .select_related("category")
        .prefetch_related(VARIANTS_WITH_STOCK)
        .order_by("name", "pk")
    )
    for product in products:
        product.homepage_category = root
        rows[product.row_id]["products"].append(product)
    return [row for row in rows.values() if row["products"]]


@require_safe
def catalogue_redirect(request):
    """Old saved catalogue links lead to the single current storefront."""
    parameters = request.GET.urlencode()
    target = reverse("home")
    if parameters:
        target += "?" + parameters
    return redirect(target + "#rtsb-container-138192095")


def storefront_categories():
    """Return active, reachable categories, including their breadcrumb paths.

    Each parent is followed by its children. Siblings sort by position, then name.
    """
    children = {}
    for category in Category.objects.with_parent_usage().order_by("position", Lower("name"), "pk"):
        children.setdefault(category.parent_id, []).append(category)
    visible, seen = [], set()
    stack = [(category, []) for category in reversed(children.get(None, []))]
    while stack:
        category, ancestors = stack.pop()
        if not category.is_active or category.pk in seen:
            continue
        seen.add(category.pk)
        path = [*ancestors, category.name]
        visible.append({"category": category, "path": " / ".join(path)})
        stack.extend((child, path) for child in reversed(children.get(category.pk, [])))
    return visible


def storefront_category_scope(categories, category_id):
    # Storefront categories visit each reachable parent before its children.
    scope = {category_id}
    for entry in categories:
        category = entry["category"]
        if category.parent_id in scope:
            scope.add(category.pk)
    return scope


@require_safe
def public_category_photo(request, pk):
    category = next(
        (entry["category"] for entry in storefront_categories() if entry["category"].pk == pk),
        None,
    )
    if category is None:
        raise Http404
    return serve_catalog_photo(category.photo)


@require_safe
def public_brand_logo(request, pk):
    brand = get_object_or_404(Brand, pk=pk, is_active=True)
    return serve_catalog_photo(brand.logo)


@require_safe
def category_list(request):
    categories = storefront_categories()
    return render(
        request,
        "catalog/categories.html",
        {
            "categories": Paginator(categories, DIRECTORY_PAGE_SIZE).get_page(
                request.GET.get("page")
            ),
            "footer_categories": categories,
            "page_title": "Categories",
        },
    )


@require_safe
@site.admin_view
def category_photo(request, pk):
    category = get_object_or_404(Category, pk=pk)
    if not site._registry[Category].has_view_permission(request, category):
        raise PermissionDenied
    return serve_catalog_photo(category.photo)


def serve_catalog_photo(photo):
    if not photo:
        raise Http404
    extension = photo.name.rsplit(".", 1)[-1].lower()
    content_type = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(extension)
    if not content_type:
        raise Http404
    try:
        response = FileResponse(photo.open("rb"), content_type=content_type)
    except FileNotFoundError as exc:
        raise Http404 from exc
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


def serve_product_photo(photo):
    return serve_catalog_photo(photo.image)


@require_safe
@site.admin_view
def product_photo(request, pk):
    if not (
        request.user.has_perm("catalog.view_product")
        or request.user.has_perm("catalog.change_product")
    ):
        raise PermissionDenied
    return serve_product_photo(get_object_or_404(ProductPhoto, pk=pk))


@require_safe
def product_list(request):
    products = (
        Product.objects.visible().select_related("category").prefetch_related(VARIANTS_WITH_STOCK)
    )
    page = Paginator(products, DIRECTORY_PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "catalog/products.html", {"products": page, "page_title": "Products"})


@require_safe
def storefront_directory(request, page_title):
    context = {"page_title": page_title}
    if page_title == "Brands":
        brands = Brand.objects.filter(is_active=True).only("name", "logo")
        context["brands"] = Paginator(brands, DIRECTORY_PAGE_SIZE).get_page(request.GET.get("page"))
    else:
        context["storefront"] = StorefrontSettings.get_settings()
    return render(request, "catalog/storefront/directory.html", context)


@require_safe
def legal_page(request, slug):
    page = POLICY_PAGES_BY_SLUG.get(slug)
    if page is None:
        raise Http404
    storefront = StorefrontSettings.get_settings()
    return render(
        request,
        "catalog/storefront/policy_page.html",
        {
            "page_title": page["title"],
            "policy_content": policy_html(getattr(storefront, page["field"]), storefront),
            "storefront": storefront,
        },
    )


@require_safe
@site.admin_view
def catalog_view(request):
    product_admin = site._registry[Product]
    if not product_admin.has_view_permission(request):
        raise PermissionDenied
    visible_products = Product.objects.visible()
    products = visible_products.select_related("category").prefetch_related(VARIANTS_WITH_STOCK)
    query = request.GET.get("q", "").replace("\x00", "").strip()
    selected_category = request.GET.get("category", "").strip()
    catalog_filter_error = ""
    if query:
        products = products.filter(Q(name__icontains=query) | Q(variants__sku__icontains=query))
    if selected_category:
        if selected_category.isdecimal():
            products = products.filter(category_id=selected_category)
        else:
            catalog_filter_error = "That category filter is not valid. Showing all products."
            selected_category = ""
    context = {
        **site.each_context(request),
        "title": "Catalog",
        "opts": Product._meta,
        "products": Paginator(products, DIRECTORY_PAGE_SIZE).get_page(request.GET.get("page")),
        "list_filters": [
            list_filter(
                request,
                "category",
                "Category",
                "All categories",
                [
                    (str(pk), name)
                    for pk, name in Category.objects.filter(
                        pk__in=visible_products.values("category_id")
                    )
                    .order_by("name")
                    .values_list("pk", "name")
                ],
            )
            | {"selected": selected_category}
        ],
        "query": query,
        "catalog_filter_error": catalog_filter_error,
        "can_add_product": product_admin.has_add_permission(request),
        "can_change_product": product_admin.has_change_permission(request),
    }
    return render(request, "catalog/catalog.html", context)


@require_safe
def public_product_photo(request, pk):
    photo = get_object_or_404(
        ProductPhoto, pk=pk, variant__is_active=True, variant__product__in=Product.objects.visible()
    )
    return serve_product_photo(photo)
