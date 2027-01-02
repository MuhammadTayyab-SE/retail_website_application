from urllib.parse import urlencode

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.formats import date_format
from django.utils.html import format_html
from django.views.decorators.http import require_safe

from catalog.banner_forms import BANNER_LOOKUP_PERMISSIONS, BannerForm, can_lookup_banner_targets
from catalog.banner_placements import CATEGORY_RAIL, PLACEMENTS
from catalog.banners import matching_banner_ids
from catalog.models import Banner, Brand, Category, Product
from config.admin import site
from config.admin_lists import list_filter

BANNER_LIST_FILTERS = (
    (
        "placement__exact",
        "Placement",
        "All placements",
        tuple((key, frame.label) for key, frame in PLACEMENTS.items()),
    ),
    ("is_active__exact", "Activation", "Any activation", (("1", "Enabled"), ("0", "Inactive"))),
    ("publication__exact", "Publication", "Any publication mode", Banner.Publication.choices),
    (
        "is_default__exact",
        "Banner type",
        "All banner types",
        (("0", "Promotions"), ("1", "Fallbacks")),
    ),
    (
        "archived_at__isempty",
        "Archive",
        "Current and archived",
        (("1", "Current"), ("0", "Archived")),
    ),
)
CATEGORY_SCOPE = "placement_category__id__exact"


@admin.register(Banner, site=site)
class BannerAdmin(admin.ModelAdmin):
    form = BannerForm
    change_list_template = "admin/catalog/banner/change_list.html"
    change_form_template = "admin/catalog/banner/change_form.html"
    list_display = (
        "banner_identity",
        "status_badge",
        "placement_label",
        "target_summary",
        "publication_details",
        "row_actions",
    )
    list_display_links = ("banner_identity",)
    list_select_related = ("placement_category",)
    list_filter = (
        "placement",
        "publication",
        "is_active",
        "is_default",
        ("archived_at", admin.EmptyFieldListFilter),
    )
    search_fields = ("name", "placement_category__name", "alt_text")
    actions = ("activate", "deactivate", "archive", "restore", "duplicate")
    actions_on_top = False
    actions_on_bottom = True
    fieldsets = (
        ("Placement", {"fields": ("name", "placement", "placement_category", "alt_text")}),
        (
            "Artwork",
            {
                "fields": (
                    "desktop_image",
                    "desktop_crop",
                    "mobile_image",
                    "mobile_crop",
                    "review_crop",
                )
            },
        ),
        (
            "Shop targeting",
            {
                "classes": ("banner-shop-targeting",),
                "fields": (
                    "target_mode",
                    "category",
                    "subcategory",
                    "brand",
                    "product",
                    "sale_only",
                    "min_price",
                    "max_price",
                ),
            },
        ),
        (
            "Publication",
            {
                "fields": (
                    "publication",
                    "is_active",
                    "starts_at",
                    "ends_at",
                    "priority",
                    "display_order",
                    "is_default",
                )
            },
        ),
    )

    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)

        class RequestBannerForm(base):
            def __init__(self, *args, **options):
                super().__init__(*args, user=request.user, **options)

        return RequestBannerForm

    def get_queryset(self, request):
        # Keep retired banner uploads intact and out of the placement editor.
        return super().get_queryset(request).filter(placement__in=PLACEMENTS.keys())

    def get_urls(self):
        return [
            path(
                "placements/",
                self.admin_site.admin_view(self.placement_view),
                name="catalog_banner_placements",
            ),
            path(
                "lookup/<str:field>/",
                self.admin_site.admin_view(self.lookup),
                name="catalog_banner_lookup",
            ),
            path(
                "<int:pk>/preview/<str:device>/",
                self.admin_site.admin_view(self.preview),
                name="catalog_banner_preview",
            ),
        ] + super().get_urls()

    def render_change_form(self, request, context, *args, **kwargs):
        context["banner_frames"] = {
            key: {"desktop": frame.desktop, "mobile": frame.mobile, "carousel": frame.carousel}
            for key, frame in PLACEMENTS.items()
        }
        return super().render_change_form(request, context, *args, **kwargs)

    def changelist_view(self, request, extra_context=None):
        from catalog.views import storefront_categories

        query = request.GET.copy()
        if "placement__exact" in query and query["placement__exact"] != CATEGORY_RAIL:
            query.pop(CATEGORY_SCOPE, None)
        for name, *_ in BANNER_LIST_FILTERS:
            if query.get(name) == "":
                query.pop(name)
        request.GET = query
        response = super().changelist_view(request, extra_context)
        if getattr(response, "context_data", None) and (
            change_list := response.context_data.get("cl")
        ):
            current = [
                banner
                for banner in change_list.result_list
                if self.publication_status(banner) == "Active"
            ]
            if current:
                matches = matching_banner_ids(current, storefront_categories())
                for banner in current:
                    banner._no_matching_products = banner.pk not in matches
            placement = query.get("placement__exact")
            category_id = query.get(CATEGORY_SCOPE)
            category = (
                Category.objects.filter(pk=category_id).first()
                if category_id
                and category_id.isascii()
                and category_id.isdecimal()
                and len(category_id) <= 19
                and int(category_id) <= 2**63 - 1
                else None
            )
            add_query = {}
            if placement in PLACEMENTS:
                add_query["placement"] = placement
                if category and placement == CATEGORY_RAIL:
                    add_query["placement_category"] = category.pk
            add_url = reverse("admin:catalog_banner_add")
            if add_query:
                add_url = f"{add_url}?{urlencode(add_query)}"
            filters = [list_filter(request, *field) for field in BANNER_LIST_FILTERS]
            if category:
                filters.append(
                    list_filter(
                        request, CATEGORY_SCOPE, "Category", "", [(str(category.pk), category.name)]
                    )
                    | {"type": "hidden"}
                )
            filters.append(
                list_filter(
                    request,
                    "o",
                    "Sort by",
                    "Default order",
                    [
                        (f"{prefix}{change_list.list_display.index(name)}", label)
                        for name, prefix, label in (
                            ("banner_identity", "", "Banner name A to Z"),
                            ("banner_identity", "-", "Banner name Z to A"),
                            ("placement_label", "", "Placement"),
                            ("publication_details", "", "Publication mode"),
                        )
                    ],
                )
            )
            response.context_data.update(
                list_filters=filters,
                banner_filtered=bool(change_list.query or change_list.has_active_filters),
                banner_add_url=add_url,
            )
        return response

    @method_decorator(require_safe)
    def placement_view(self, request):
        from catalog.views import storefront_categories

        if not self.has_view_permission(request):
            raise PermissionDenied
        groups = [
            (key, None, frame.label) for key, frame in PLACEMENTS.items() if key != CATEGORY_RAIL
        ]
        groups.extend(
            (CATEGORY_RAIL, entry["category"].pk, entry["category"].name)
            for entry in storefront_categories()
            if entry["category"].parent_id is None
        )
        change_list = reverse("admin:catalog_banner_changelist")
        add = reverse("admin:catalog_banner_add") if self.has_add_permission(request) else None
        term = request.GET.get("q", "").replace("\x00", "").strip()[:100]
        counts = {
            (row["placement"], row["placement_category_id"]): row["total"]
            for row in Banner.objects.order_by()
            .values("placement", "placement_category_id")
            .annotate(total=Count("pk"))
        }
        fixed_placements, category_placements = [], []
        for key, category, label in groups:
            if term and term.casefold() not in label.casefold():
                continue
            filters = {"placement__exact": key}
            initial = {"placement": key}
            if category:
                filters[CATEGORY_SCOPE] = category
                initial["placement_category"] = category
            section = category_placements if category else fixed_placements
            section.append(
                {
                    "label": label,
                    "frame": PLACEMENTS[key],
                    "count": counts.get((key, category), 0),
                    "list_url": f"{change_list}?{urlencode(filters)}",
                    "add_url": f"{add}?{urlencode(initial)}" if add else "",
                }
            )
        return TemplateResponse(
            request,
            "admin/catalog/banner/placements.html",
            {
                **self.admin_site.each_context(request),
                "title": "Banner placements",
                "opts": self.model._meta,
                "fixed_placements": fixed_placements,
                "category_placements": category_placements,
                "placement_query": term,
            },
        )

    @method_decorator(require_safe)
    def lookup(self, request, field):
        from catalog.views import storefront_categories

        if field not in BANNER_LOOKUP_PERMISSIONS:
            raise Http404
        if not (
            (self.has_add_permission(request) or self.has_change_permission(request))
            and can_lookup_banner_targets(request.user, field)
        ):
            raise PermissionDenied
        term = request.GET.get("q", "").replace("\x00", "").strip()[:100]
        page = request.GET.get("page", "1")
        page = int(page) if page.isascii() and page.isdecimal() and len(page) <= 4 else 1
        offset = (max(1, page) - 1) * 20
        if field == "brand":
            results = list(
                Brand.objects.filter(is_active=True, name__icontains=term).values_list(
                    "pk", "name"
                )[offset : offset + 21]
            )
        else:
            categories = storefront_categories()
            if field == "product":
                results = list(
                    Product.objects.visible(
                        category_ids=[item["category"].pk for item in categories]
                    )
                    .filter(name__icontains=term)
                    .values_list("pk", "name")[offset : offset + 21]
                )
            else:
                nested = field == "subcategory"
                results = [
                    (entry["category"].pk, entry["path"])
                    for entry in categories
                    if (entry["category"].parent_id is not None) == nested
                    and term.casefold() in entry["path"].casefold()
                ][offset : offset + 21]
        return JsonResponse(
            {
                "results": [{"id": pk, "text": label} for pk, label in results[:20]],
                "pagination": {"more": len(results) > 20},
            }
        )

    @method_decorator(require_safe)
    def preview(self, request, pk, device):
        from catalog.banner_media import banner_image_response

        banner = get_object_or_404(Banner, pk=pk)
        if not self.has_view_permission(request, banner):
            raise PermissionDenied
        return banner_image_response(request, banner, device)

    @admin.display(description="Banner", ordering="name")
    def banner_identity(self, obj):
        return format_html(
            '<span class="banner-list-identity"><img src="{}" width="64" height="44"'
            ' alt="" loading="lazy"><span>{}</span></span>',
            reverse("admin:catalog_banner_preview", args=[obj.pk, "desktop"]),
            obj.name,
        )

    @admin.display(description="Actions")
    def row_actions(self, obj):
        return format_html(
            '<span class="category-row-actions"><a class="management-row-button" href="{}"'
            ' aria-label="Open {}">Open</a></span>',
            reverse("admin:catalog_banner_change", args=[obj.pk]),
            obj.name,
        )

    @admin.display(description="Placement", ordering="placement")
    def placement_label(self, obj):
        label = obj.get_placement_display()
        if obj.placement == CATEGORY_RAIL:
            return format_html(
                '<span class="banner-list-detail">{}</span>'
                '<span class="banner-list-muted">{}</span>',
                obj.placement_category or "Unavailable category",
                label,
            )
        return label

    @admin.display(description="Status")
    def status_badge(self, obj):
        status = self.publication_status(obj)
        tone = {
            "Active": "active",
            "Scheduled": "scheduled",
            "Inactive": "neutral",
            "Archived": "neutral",
        }.get(status, "attention")
        return format_html('<span class="banner-status banner-status--{}">{}</span>', tone, status)

    @admin.display(description="Publication", ordering="publication")
    def publication_details(self, obj):
        dates = []
        if obj.starts_at:
            dates.append(
                f"Starts {date_format(timezone.localtime(obj.starts_at), 'SHORT_DATETIME_FORMAT')}"
            )
        if obj.ends_at:
            dates.append(
                f"Ends {date_format(timezone.localtime(obj.ends_at), 'SHORT_DATETIME_FORMAT')}"
            )
        order = (
            f"Slide order {obj.display_order}"
            if PLACEMENTS[obj.placement].carousel
            else f"Priority {obj.priority}"
        )
        if obj.is_default:
            designation = "Default" if PLACEMENTS[obj.placement].carousel else "Fallback"
            order = f"{designation} · {order}"
        return format_html(
            '<span class="banner-list-detail">{}</span>'
            '<span class="banner-list-muted">{}</span><span class="banner-list-muted">{}</span>',
            obj.get_publication_display(),
            " · ".join(dates),
            order,
        )

    @admin.display(description="Targeting")
    def target_summary(self, obj):
        if obj.target_mode == Banner.Targeting.ALL:
            return "All products"
        summary = [f"{len(ids)} {name}" for name, ids in obj.target_ids.items() if ids]
        if obj.sale_only:
            summary.append("On sale")
        if obj.min_price is not None:
            summary.append(f"From PKR {obj.min_price}")
        if obj.max_price is not None:
            summary.append(f"Up to PKR {obj.max_price}")
        return ", ".join(summary)

    @admin.display(description="Status")
    def publication_status(self, obj):
        if obj.archived_at:
            return "Archived"
        if obj.placement == CATEGORY_RAIL and not (
            obj.placement_category
            and obj.placement_category.is_active
            and obj.placement_category.parent_id is None
        ):
            return "Unavailable placement"
        if not obj.is_active:
            return "Inactive"
        if obj.publication == Banner.Publication.SCHEDULED:
            now = timezone.now()
            if obj.ends_at and obj.ends_at <= now:
                return "Expired"
            if obj.starts_at and obj.starts_at > now:
                return "Scheduled"
        if getattr(obj, "_no_matching_products", False):
            return "Active · no matching products"
        return "Active"

    def _update(self, request, queryset, **values):
        updated = 0
        for pk in queryset.values_list("pk", flat=True):
            try:
                with transaction.atomic():
                    banner = Banner.objects.select_for_update().get(pk=pk)
                    for name, value in values.items():
                        setattr(banner, name, value)
                    banner.save(update_fields=values)
                updated += 1
            except (ValidationError, IntegrityError, Banner.DoesNotExist):
                self.message_user(request, f"Banner {pk} could not be updated.", messages.ERROR)
        self.message_user(request, f"Updated {updated} banners.", messages.SUCCESS)

    @admin.action(description="Activate selected banners", permissions=["change"])
    def activate(self, request, queryset):
        self._update(request, queryset.filter(archived_at__isnull=True), is_active=True)

    @admin.action(description="Deactivate selected banners", permissions=["change"])
    def deactivate(self, request, queryset):
        self._update(request, queryset, is_active=False)

    @admin.action(description="Archive selected banners", permissions=["change"])
    def archive(self, request, queryset):
        self._update(
            request,
            queryset.filter(archived_at__isnull=True),
            archived_at=timezone.now(),
            is_active=False,
        )

    @admin.action(description="Restore selected banners as inactive", permissions=["change"])
    def restore(self, request, queryset):
        self._update(
            request, queryset.filter(archived_at__isnull=False), archived_at=None, is_active=False
        )

    @admin.action(description="Duplicate selected banners as inactive", permissions=["add"])
    def duplicate(self, request, queryset):
        if not self.has_view_permission(request):
            raise PermissionDenied
        for banner in queryset:
            try:
                banner.copy_inactive()
            except (ValidationError, IntegrityError, Banner.DoesNotExist):
                self.message_user(request, f"Could not duplicate {banner.name}.", messages.ERROR)
