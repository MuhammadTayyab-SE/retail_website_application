from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.db.models import Count, DecimalField, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.http import JsonResponse
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_GET

from access.models import WorkerProfile


STORE_TIMEZONE = ZoneInfo("Asia/Karachi")


def _period_bounds(days):
    end = timezone.localdate(timezone=STORE_TIMEZONE)
    start = end - timedelta(days=max(days - 1, 0))
    return start, end


def _period_change(current, previous):
    current = Decimal(str(current or 0))
    previous = Decimal(str(previous or 0))
    if previous == 0:
        return 0 if current == 0 else 100
    return float(((current - previous) / previous * 100).quantize(Decimal("0.1")))


def _dashboard_payload(user, period):
    from checkout.models import Order, OrderItem

    allowed = {
        "7": 7,
        "30": 30,
        "90": 90,
        "365": 365,
    }
    days = allowed.get(str(period), 30)
    end_day = timezone.localdate(timezone=STORE_TIMEZONE)
    end = end_day
    start = end - timedelta(days=days - 1)
    current_start = datetime.combine(start, time.min, STORE_TIMEZONE)
    current_end = datetime.combine(end_day, time.max, STORE_TIMEZONE)
    previous_end = current_start - timedelta(microseconds=1)
    previous_start = current_start - timedelta(days=days)

    can_view_orders = user.is_superuser or (
        user.has_perm("checkout.view_order") or user.has_perm("checkout.change_order")
    )
    can_view_products = user.is_superuser or (
        user.has_perm("catalog.view_product") or user.has_perm("catalog.change_product")
    )
    can_view_stock = user.is_superuser or (
        user.has_perm("catalog.view_inventorybalance")
        or user.has_perm("catalog.adjust_variant_stock")
    )

    revenue = Decimal("0")
    orders_count = 0
    paid_count = 0
    units = Decimal("0")
    previous_revenue = Decimal("0")
    previous_orders = 0
    previous_paid_count = 0
    chart_orders = []

    if can_view_orders:
        current_orders = Order.objects.filter(
            created_at__gte=current_start,
            created_at__lte=current_end,
        ).exclude(status="cancelled")
        previous_orders_qs = Order.objects.filter(
            created_at__gte=previous_start,
            created_at__lte=previous_end,
        ).exclude(status="cancelled")
        totals = current_orders.aggregate(
            order_count=Count("pk"),
            paid_count=Count("pk", filter=Q(payment_status="paid")),
            revenue=Coalesce(
                Sum("total", filter=Q(payment_status="paid")),
                Decimal("0"),
                output_field=DecimalField(max_digits=16, decimal_places=2),
            ),
        )
        previous_totals = previous_orders_qs.aggregate(
            order_count=Count("pk"),
            paid_count=Count("pk", filter=Q(payment_status="paid")),
            revenue=Coalesce(
                Sum("total", filter=Q(payment_status="paid")),
                Decimal("0"),
                output_field=DecimalField(max_digits=16, decimal_places=2),
            ),
        )
        revenue = totals["revenue"]
        orders_count = totals["order_count"]
        paid_count = totals["paid_count"]
        previous_revenue = previous_totals["revenue"]
        previous_orders = previous_totals["order_count"]
        previous_paid_count = previous_totals["paid_count"]

        units = (
            OrderItem.objects.filter(
                order__created_at__gte=current_start,
                order__created_at__lte=current_end,
            )
            .exclude(order__status="cancelled")
            .aggregate(total=Coalesce(Sum("quantity"), Decimal("0")))["total"]
        )

        if days == 365:
            series_start = start.replace(day=1)
            chart_orders = [
                {
                    "label": f"{series_start.year}-{str(series_start.month).zfill(2)}",
                    "orders": 0,
                    "revenue": 0,
                    "units": 0,
                }
            ]
            chart_orders.clear()
            for offset in range(12):
                month_start = (series_start.replace(day=1) + timedelta(days=32 * offset)).replace(day=1)
                if month_start.year > end_day.year or (
                    month_start.year == end_day.year and month_start.month > end_day.month
                ):
                    break
                chart_orders.append(
                    {
                        "label": month_start.strftime("%b"),
                        "orders": 0,
                        "revenue": 0,
                        "units": 0,
                    }
                )
            paid_monthly = (
                current_orders.filter(payment_status="paid")
                .annotate(month=TruncDate("created_at", tzinfo=STORE_TIMEZONE))
                .values("month")
                .annotate(revenue=Sum("total"), orders=Count("pk"))
                .order_by("month")
            )
            for row in paid_monthly:
                label = row["month"].strftime("%b")
                for point in chart_orders:
                    if point["label"] == label:
                        point["revenue"] = float(row["revenue"] or 0)
                        point["orders"] = row["orders"]
                        break
            for point in chart_orders:
                month_start = next(
                    (
                        month
                        for month in (
                            (series_start.replace(day=1) + timedelta(days=32 * offset)).replace(day=1)
                            for offset in range(12)
                        )
                        if month.strftime("%b") == point["label"]
                    ),
                    None,
                )
                if month_start is None:
                    continue
                if month_start.year == end_day.year and month_start.month == end_day.month:
                    month_end = end_day
                else:
                    next_month = (
                        month_start.replace(year=month_start.year + 1, month=1)
                        if month_start.month == 12
                        else month_start.replace(month=month_start.month + 1)
                    )
                    month_end = next_month - timedelta(days=1)
                month_units = (
                    OrderItem.objects.filter(
                        order__created_at__gte=datetime.combine(month_start, time.min, STORE_TIMEZONE),
                        order__created_at__lte=datetime.combine(month_end, time.max, STORE_TIMEZONE),
                    )
                    .exclude(order__status="cancelled")
                    .aggregate(total=Coalesce(Sum("quantity"), Decimal("0")))["total"]
                )
                point["units"] = float(month_units)
        else:
            daily = {
                row["day"]: row
                for row in current_orders.annotate(
                    day=TruncDate("created_at", tzinfo=STORE_TIMEZONE)
                )
                .values("day")
                .annotate(
                    orders=Count("pk"),
                    revenue=Sum("total", filter=Q(payment_status="paid")),
                )
                .order_by()
            }
            for offset in range(days):
                day = start + timedelta(days=offset)
                row = daily.get(day, {"orders": 0, "revenue": 0})
                day_units = (
                    OrderItem.objects.filter(
                        order__created_at__gte=datetime.combine(day, time.min, STORE_TIMEZONE),
                        order__created_at__lte=datetime.combine(day, time.max, STORE_TIMEZONE),
                    )
                    .exclude(order__status="cancelled")
                    .aggregate(total=Coalesce(Sum("quantity"), Decimal("0")))["total"]
                )
                chart_orders.append(
                    {
                        "label": day.strftime("%d %b"),
                        "orders": row["orders"],
                        "revenue": float(row["revenue"] or 0),
                        "units": float(day_units),
                    }
                )

    aov = revenue / paid_count if paid_count else Decimal("0")
    previous_aov = previous_revenue / previous_paid_count if previous_paid_count else Decimal("0")

    order_overview = {}
    if can_view_orders:
        order_overview = Order.objects.aggregate(
            pending=Count("pk", filter=Q(status="placed")),
            processing=Count("pk", filter=Q(status="processing")),
            ready=Count("pk", filter=Q(status="ready_for_pickup")),
            shipped=Count("pk", filter=Q(status="shipped")),
            delivered=Count(
                "pk",
                filter=Q(status__in=["delivered", "collected", "complete"]),
            ),
            cancelled=Count("pk", filter=Q(status="cancelled")),
        )

    inventory = {}
    top_products = []
    if can_view_products:
        from catalog.models import InventoryBalance, Product, ProductVariant

        inventory = Product.objects.aggregate(
            total=Count("pk"),
            active=Count("pk", filter=Q(is_active=True)),
            inactive=Count("pk", filter=Q(is_active=False)),
            on_sale=Count(
                "pk",
                filter=Q(variants__is_active=True, variants__is_on_sale=True),
                distinct=True,
            ),
        )
        out_ids = set(
            InventoryBalance.objects.filter(
                variant__is_active=True,
                on_hand__lte=F("reserved"),
            ).values_list("variant__product_id", flat=True)
        )
        low_ids = set(
            InventoryBalance.objects.filter(
                variant__is_active=True,
                on_hand__gt=F("reserved"),
            )
            .annotate(available=F("on_hand") - F("reserved"))
            .filter(available__gt=0)
            .filter(available__lte=F("low_stock_threshold"))
            .values_list("variant__product_id", flat=True)
        )
        inventory["out_of_stock"] = len(out_ids)
        inventory["low_stock"] = len(low_ids)

        if can_view_orders:
            top_rows = (
                OrderItem.objects.filter(
                    order__created_at__gte=current_start,
                    order__created_at__lte=current_end,
                )
                .exclude(order__status="cancelled")
                .values("product_id", "name")
                .annotate(
                    units=Sum("quantity"),
                    revenue=Sum("line_total"),
                )
                .order_by("-revenue", "name")[:5]
            )
            product_categories = dict(
                Product.objects.filter(
                    pk__in=[row["product_id"] for row in top_rows if row["product_id"]]
                ).values_list("pk", "category__name")
            )
            top_products = [
                {
                    "name": row["name"],
                    "category": product_categories.get(row["product_id"], ""),
                    "units": float(row["units"] or 0),
                    "revenue": float(row["revenue"] or 0),
                }
                for row in top_rows
            ]

    return {
        "period": days,
        "can_view_orders": can_view_orders,
        "can_view_products": can_view_products,
        "can_view_stock": can_view_stock,
        "revenue": float(revenue),
        "orders": orders_count,
        "units": float(units),
        "aov": float(aov),
        "pending": order_overview.get("pending", 0) if order_overview else 0,
        "revenue_change": _period_change(revenue, previous_revenue),
        "orders_change": _period_change(orders_count, previous_orders),
        "aov_change": _period_change(aov, previous_aov),
        "order_overview": order_overview,
        "inventory": inventory,
        "top_products": top_products,
        "chart": chart_orders,
    }


@require_GET
def dashboard_data(request):
    payload = _dashboard_payload(request.user, request.GET.get("period", "30"))
    if not (
        payload["can_view_orders"]
        or payload["can_view_products"]
        or payload["can_view_stock"]
    ):
        return JsonResponse({"error": "Permission denied."}, status=403)
    return JsonResponse(payload)


class RetailAdminAuthenticationForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser and not (
            user.pk and WorkerProfile.objects.filter(user=user, role__isnull=False).exists()
        ):
            raise self.get_invalid_login_error()


class RetailAdminSite(AdminSite):
    login_form = RetailAdminAuthenticationForm
    login_template = "retail_admin/login.html"
    index_template = "retail_admin/index.html"
    index_title = "Store overview"
    site_header = "Retail administration"
    site_title = "Retail admin"

    def get_app_list(self, request, app_label=None):
        apps = super().get_app_list(request, app_label)
        names = {"User": "Workers", "AuditEvent": "Activity log"}
        for app in apps:
            if app["app_label"] == "catalog":
                app["models"] = [
                    model for model in app["models"] if model["object_name"] != "ProductVariant"
                ]
            if app["app_label"] == "auth":
                app["name"] = "Employees"
            for model in app["models"]:
                model["name"] = names.get(model["object_name"], model["name"])
        return apps

    def each_context(self, request):
        context = super().each_context(request)
        context["has_team_navigation"] = any(
            app["app_label"] != "catalog" and any(model.get("admin_url") for model in app["models"])
            for app in context["available_apps"]
        )
        route = request.resolver_match.url_name if request.resolver_match else ""
        product_editors = {
            "catalog_product_add",
            "catalog_product_change",
            "catalog_product_variant_add",
            "catalog_product_variant_change",
        }
        stock_forms = {"catalog_product_stock", "catalog_stock_adjustment"}
        context["is_product_editor"] = route in product_editors
        context["uses_product_form_styles"] = route in (product_editors | stock_forms)
        context["is_product_list"] = route == "catalog_product_changelist"
        context["is_catalog_workspace"] = route == "catalog-view"
        context["is_inventory_workspace"] = (
            route.startswith("catalog_stock_") or route in stock_forms
        )
        context["is_banner_workspace"] = route.startswith("catalog_banner_")
        context["is_news_workspace"] = route.startswith("catalog_homepagenews_")
        context["is_settings_workspace"] = (
            context["is_banner_workspace"]
            or context["is_news_workspace"]
            or route in {"settings", "order-settings", "password_change", "password_change_done"}
        )
        context["is_catalog_navigation"] = (
            context["is_catalog_workspace"]
            or route.startswith(("catalog_category_", "catalog_parent_", "catalog_brand_"))
            or (route.startswith("catalog_product_") and not context["is_inventory_workspace"])
        )
        context["is_order_navigation"] = route == "orders" or (
            route.startswith("order-") and route != "order-settings"
        )
        context["is_team_navigation"] = route.startswith(("auth_user_", "access_"))
        context["workspace_header"] = {
            "index": "Overview",
            "catalog_category_changelist": "Categories",
            "catalog_brand_changelist": "Brands",
            "catalog_brand_add": "Brands / Add brand",
            "catalog_brand_change": "Brands / Details",
            "catalog_banner_changelist": "Settings / Banners",
            "catalog_banner_add": "Settings / Banners / Add banner",
            "catalog_banner_change": "Settings / Banners / Details",
            "catalog_banner_placements": "Settings / Banners / Placements",
            "catalog_homepagenews_changelist": "Settings / Announcements",
            "catalog_homepagenews_add": "Settings / Announcements / Add announcement",
            "catalog_homepagenews_change": "Settings / Announcements / Details",
            "catalog_homepagenews_delete": "Settings / Announcements / Remove announcement",
            "catalog_parent_categories": "Parent Categories",
            "settings": "Settings",
            "orders": "All orders",
            "order-detail": "Orders / Details",
            "order-status": "Orders / Update status",
            "order-payment": "Orders / Payment",
            "order-note": "Orders / Notes",
            "order-label": "Orders / Delivery label",
            "order-settings": "Settings / Orders",
            "password_change": "Settings / Change password",
            "password_change_done": "Settings / Change password",
            "auth_user_changelist": "Workers",
            "auth_user_add": "Workers / Add worker",
            "auth_user_change": "Workers / Account",
            "auth_user_password_change": "Workers / Reset password",
            "access_role_changelist": "Roles",
            "access_role_add": "Roles / Add role",
            "access_role_change": "Roles / Edit role",
            "access_auditevent_changelist": "Activity log",
            "access_auditevent_change": "Activity log / Entry",
        }.get(route)
        context["can_view_categories"] = request.user.has_perm(
            "catalog.view_category"
        ) or request.user.has_perm("catalog.change_category")
        context["can_view_parents"] = request.user.has_perm(
            "catalog.view_parentcategory"
        ) or request.user.has_perm("catalog.change_parentcategory")
        context["can_add_categories"] = request.user.has_perm("catalog.add_category")
        context["can_add_parents"] = request.user.has_perm("catalog.add_parentcategory")
        context["can_view_products"] = request.user.has_perm(
            "catalog.view_product"
        ) or request.user.has_perm("catalog.change_product")
        context["can_add_products"] = request.user.has_perm("catalog.add_product")
        can_adjust_stock = request.user.has_perm("catalog.adjust_variant_stock")
        context["can_view_stock"] = (
            request.user.has_perm("catalog.view_inventorybalance") or can_adjust_stock
        )
        context["stock_navigation"] = [
            {
                "route": "admin:catalog_stock_overview",
                "title": "Stock Overview",
                "active": route == "catalog_stock_overview",
                "visible": context["can_view_stock"],
            },
            {
                "route": "admin:catalog_stock_adjustments",
                "title": "Adjustments",
                "active": route
                in {
                    "catalog_stock_adjustments",
                    "catalog_stock_adjustment",
                    "catalog_product_stock",
                },
                "visible": can_adjust_stock,
            },
            {
                "route": "admin:catalog_stock_histories",
                "title": "History",
                "active": route in {"catalog_stock_histories", "catalog_stock_history"},
                "visible": context["can_view_stock"],
            },
        ]
        context["can_view_brands"] = request.user.has_perm(
            "catalog.view_brand"
        ) or request.user.has_perm("catalog.change_brand")
        context["can_view_banners"] = request.user.has_perm(
            "catalog.view_banner"
        ) or request.user.has_perm("catalog.change_banner")
        context["can_view_homepage_news"] = request.user.has_perm(
            "catalog.view_homepagenews"
        ) or request.user.has_perm("catalog.change_homepagenews")
        context["can_view_orders"] = request.user.has_perm(
            "checkout.view_order"
        ) or request.user.has_perm("checkout.change_order")
        context["can_view_order_settings"] = request.user.has_perm(
            "checkout.view_deliverypolicy"
        ) or request.user.has_perm("checkout.change_deliverypolicy")
        from checkout.admin_views import ORDER_SECTIONS

        section = (
            request.resolver_match.kwargs.get("section", "all") if request.resolver_match else "all"
        )
        context["order_navigation"] = [
            {
                "key": key,
                "title": title,
                "active": key == section
                and route
                in {
                    "orders",
                    "order-workspace",
                    "order-detail",
                    "order-status",
                    "order-payment",
                    "order-note",
                    "order-label",
                },
            }
            for key, (title, _) in ORDER_SECTIONS.items()
        ]
        if route == "order-workspace" and section in ORDER_SECTIONS:
            context["workspace_header"] = ORDER_SECTIONS[section][0]
        if request.user.is_authenticated and not request.user.is_superuser:
            context["worker_role"] = (
                WorkerProfile.objects.filter(user=request.user).select_related("role").first()
            )
        return context

    def get_urls(self):
        from catalog import stock_admin
        from checkout import admin_views

        return [
            path("dashboard/data/", self.admin_view(dashboard_data), name="dashboard-data"),
            path(
                "stock/", self.admin_view(stock_admin.stock_overview), name="catalog_stock_overview"
            ),
            path(
                "stock/adjustments/",
                self.admin_view(stock_admin.stock_overview),
                {"section": "adjustments"},
                name="catalog_stock_adjustments",
            ),
            path(
                "stock/history/",
                self.admin_view(stock_admin.stock_overview),
                {"section": "history"},
                name="catalog_stock_histories",
            ),
            path(
                "stock/<int:variant_id>/history/",
                self.admin_view(stock_admin.stock_history),
                name="catalog_stock_history",
            ),
            path(
                "stock/<int:variant_id>/adjust/",
                self.admin_view(stock_admin.stock_adjustment),
                name="catalog_stock_adjustment",
            ),
            path("orders/", self.admin_view(admin_views.orders_dashboard), name="orders"),
            path(
                "orders/export/", self.admin_view(admin_views.orders_export), name="orders-export"
            ),
            path(
                "orders/<uuid:object_id>/",
                self.admin_view(admin_views.order_detail),
                name="order-detail",
            ),
            path(
                "orders/<uuid:object_id>/status/",
                self.admin_view(admin_views.order_status),
                name="order-status",
            ),
            path(
                "orders/<uuid:object_id>/payment/",
                self.admin_view(admin_views.order_payment),
                name="order-payment",
            ),
            path(
                "orders/<uuid:object_id>/notes/",
                self.admin_view(admin_views.order_note),
                name="order-note",
            ),
            path(
                "orders/<uuid:object_id>/receipt.pdf",
                self.admin_view(admin_views.order_receipt),
                name="order-receipt",
            ),
            path(
                "orders/<uuid:object_id>/label/",
                self.admin_view(admin_views.order_label),
                name="order-label",
            ),
            path(
                "orders/<slug:section>/",
                self.admin_view(admin_views.orders_dashboard),
                name="order-workspace",
            ),
            path(
                "settings/orders/",
                self.admin_view(admin_views.order_settings),
                name="order-settings",
            ),
            path("settings/", self.admin_view(self.settings_view), name="settings"),
        ] + super().get_urls()

    def settings_view(self, request):
        return TemplateResponse(
            request,
            "retail_admin/settings.html",
            {**self.each_context(request), "title": "Settings"},
        )

    def has_permission(self, request):
        user = request.user
        if not user.is_active or not user.is_staff:
            return False
        return bool(
            user.is_superuser
            or (user.pk and WorkerProfile.objects.filter(user=user, role__isnull=False).exists())
        )

    def index(self, request, extra_context=None):
        from django.db.models import Count, Exists, OuterRef, Q

        from access.models import AuditEvent
        from catalog.models import Category, Product

        context = dict(extra_context or {})
        dashboard_period = request.GET.get("period", "30")
        dashboard = _dashboard_payload(request.user, dashboard_period)
        context["dashboard"] = dashboard
        context["dashboard_period"] = dashboard["period"]
        context["dashboard_recent_activity"] = (
            AuditEvent.objects.all()[:4]
            if request.user.is_superuser or request.user.has_perm("access.view_auditevent")
            else []
        )
        if request.user.has_perm("catalog.view_product") or request.user.has_perm(
            "catalog.change_product"
        ):
            context["product_summary"] = Product.objects.with_selling_price().aggregate(
                total=Count("pk"),
                active=Count("pk", filter=Q(is_active=True)),
                inactive=Count("pk", filter=Q(is_active=False)),
                on_sale=Count("pk", filter=Q(display_on_sale=True)),
            )
            context["recent_products"] = Product.objects.select_related("category").order_by("-pk")[
                :5
            ]
        if not request.user.is_superuser:
            return TemplateResponse(
                request,
                "retail_admin/worker_index.html",
                {
                    **self.each_context(request),
                    **context,
                    "title": "Dashboard",
                },
            )
        if self.has_permission(request) and (
            request.user.has_perm("catalog.view_category")
            or request.user.has_perm("catalog.change_category")
        ):
            entries = Category.objects.alias(
                has_children=Exists(Category.objects.filter(parent_id=OuterRef("pk")))
            )
            categories = entries.filter(is_parent_category=False, has_children=False)
            context["parent_category_count"] = (
                entries.filter(Q(is_parent_category=True) | Q(has_children=True)).count()
                if request.user.has_perm("catalog.view_parentcategory")
                or request.user.has_perm("catalog.change_parentcategory")
                else None
            )
            context["category_summary"] = categories.aggregate(
                total=Count("pk"),
                active=Count("pk", filter=Q(is_active=True)),
                inactive=Count("pk", filter=Q(is_active=False)),
                roots=Count("pk", filter=Q(parent__isnull=True)),
            )
            context["recent_categories"] = categories.select_related("parent").order_by("-pk")[:5]
        return super().index(request, extra_context=context)


site = RetailAdminSite(name="admin")
