from django.conf import settings
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.template.response import TemplateResponse
from django.urls import path
from django.views.decorators.http import require_GET

from access.customer_auth import clear_sign_in_attempts, sign_in_allowed
from access.models import WorkerProfile
from config.admin_menu import settings_panels
from config.admin_sign_in import AdminPasswordView, admin_sign_in_code
from config.dashboard import dashboard_payload
from notifications.services import sign_in_blocked


@require_GET
def dashboard_data(request):
    payload = dashboard_payload(request.user, request.GET.get("period"))
    if not (
        payload["can_view_orders"] or payload["can_view_products"] or payload["can_view_stock"]
    ):
        return JsonResponse({"error": "Permission denied."}, status=403)
    return JsonResponse(payload)


class RetailAdminAuthenticationForm(AdminAuthenticationForm):
    def clean(self):
        username = self.cleaned_data.get("username")
        if username and not sign_in_allowed(self.request, "admin-login", username):
            sign_in_blocked()
            raise ValidationError("Too many sign-in attempts. Try again in 15 minutes.")
        cleaned = super().clean()
        if username:
            clear_sign_in_attempts(self.request, "admin-login", username)
        return cleaned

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
    site_header = "Shera Store administration"
    site_title = "Shera Store"

    def login(self, request, extra_context=None):
        if not settings.ADMIN_SIGN_IN_CODES or request.method != "POST":
            return super().login(request, extra_context)
        request.current_app = self.name
        context = {
            **self.each_context(request),
            "title": "Log in",
            "app_path": request.get_full_path(),
            **(extra_context or {}),
        }
        return AdminPasswordView.as_view(
            extra_context=context,
            authentication_form=self.login_form,
            template_name=self.login_template,
        )(request)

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
        route = request.resolver_match.url_name if request.resolver_match else ""
        context["unread_notifications"] = (
            request.user.notifications.filter(read_at__isnull=True).count()
            if request.user.is_authenticated
            else 0
        )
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
        context["can_view_storefront_settings"] = request.user.has_perm(
            "catalog.view_storefrontsettings"
        ) or request.user.has_perm("catalog.change_storefrontsettings")
        context["can_change_storefront_settings"] = request.user.has_perm(
            "catalog.change_storefrontsettings"
        )
        context["is_storefront_settings_workspace"] = route.startswith(
            "catalog_storefrontsettings_"
        )
        context["is_settings_workspace"] = (
            context["is_banner_workspace"]
            or context["is_news_workspace"]
            or route == "deal-settings"
            or context["is_storefront_settings_workspace"]
            or route.startswith("access_customerauthsettings_")
            or route in {"settings", "order-settings", "password_change", "password_change_done"}
        )
        # Pages that edit one group of settings; they lead back to the Settings page.
        context["is_settings_page"] = (
            route in {"order-settings", "deal-settings", "password_change", "password_change_done"}
            or context["is_storefront_settings_workspace"]
            or route.startswith("access_customerauthsettings_")
        )
        context["workspace_header"] = {
            "index": "Overview",
            "catalog_category_changelist": "Categories",
            "catalog_brand_changelist": "Brands",
            "catalog_brand_add": "Brands / Add brand",
            "catalog_brand_change": "Brands / Details",
            "catalog_banner_changelist": "Marketing / Banners",
            "catalog_banner_add": "Marketing / Banners / Add banner",
            "catalog_banner_change": "Marketing / Banners / Details",
            "catalog_banner_placements": "Marketing / Banners / Placements",
            "catalog_homepagenews_changelist": "Marketing / Announcements",
            "catalog_homepagenews_add": "Marketing / Announcements / Add announcement",
            "catalog_homepagenews_change": "Marketing / Announcements / Details",
            "catalog_homepagenews_delete": "Marketing / Announcements / Remove announcement",
            "catalog_storefrontsettings_changelist": "Settings / Storefront details & policies",
            "catalog_storefrontsettings_change": "Settings / Storefront details & policies",
            "catalog_deal_changelist": "Marketing / Bundle deals",
            "catalog_deal_add": "Marketing / Bundle deals / Add deal",
            "catalog_deal_change": "Marketing / Bundle deals / Details",
            "checkout_coupon_changelist": "Marketing / Coupons",
            "checkout_coupon_add": "Marketing / Coupons / Add coupon",
            "checkout_coupon_change": "Marketing / Coupons / Details",
            "checkout_coupon_performance": "Reports / Coupon performance",
            "checkout_coupon_delete": "Marketing / Coupons / Delete coupon",
            "deal-settings": "Marketing / Deal of the Week",
            "notifications_campaign_changelist": "Marketing / Campaigns",
            "notifications_campaign_add": "Marketing / Campaigns / Add campaign",
            "notifications_campaign_change": "Marketing / Campaigns / Details",
            "notifications_campaign_delete": "Marketing / Campaigns / Delete campaign",
            "notifications": "Notifications",
            "catalog_parent_categories": "Parent Categories",
            "settings": "Settings",
            "orders": "All orders",
            "order-detail": "Orders / Details",
            "order-status": "Orders / Update status",
            "order-payment": "Orders / Payment",
            "order-note": "Orders / Notes",
            "order-label": "Orders / Delivery label",
            "order-settings": "Settings / Orders",
            "access_customerauthsettings_change": "Settings / Customer authentication",
            "password_change": "Team & security / Change password",
            "password_change_done": "Team & security / Change password",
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
        context["can_view_deals"] = request.user.has_perm(
            "catalog.view_deal"
        ) or request.user.has_perm("catalog.change_deal")
        context["can_view_coupons"] = request.user.has_perm(
            "checkout.view_coupon"
        ) or request.user.has_perm("checkout.change_coupon")
        context["can_view_campaigns"] = request.user.has_perm(
            "notifications.view_campaign"
        ) or request.user.has_perm("notifications.change_campaign")
        context["can_view_deal_settings"] = request.user.has_perm(
            "catalog.view_dealsettings"
        ) or request.user.has_perm("catalog.change_dealsettings")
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
        from catalog.deal_admin import deal_settings, deal_settings_banner
        from checkout import admin_views
        from notifications.views import admin_notifications

        return [
            path(
                "notifications/",
                self.admin_view(admin_notifications),
                {"site": self},
                name="notifications",
            ),
            path("login/code/", admin_sign_in_code, {"site": self}, name="login-code"),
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
            path(
                "settings/deals/",
                deal_settings,
                name="deal-settings",
            ),
            path(
                "settings/deals/banner/",
                self.admin_view(deal_settings_banner),
                name="deal-settings-banner",
            ),
            path("settings/", self.admin_view(self.settings_view), name="settings"),
        ] + super().get_urls()

    def settings_view(self, request):
        context = {**self.each_context(request), "title": "Settings", "request": request}
        query = request.GET.get("q", "").strip()[:100]
        context.update(query=query, panels=settings_panels(context, query))
        return TemplateResponse(request, "retail_admin/settings.html", context)

    def has_permission(self, request):
        user = request.user
        if not user.is_active or not user.is_staff:
            return False
        return bool(
            user.is_superuser
            or (user.pk and WorkerProfile.objects.filter(user=user, role__isnull=False).exists())
        )

    def index(self, request, extra_context=None):
        from django.db.models import Count, Q

        from access.models import AuditEvent
        from catalog.models import Product

        context = dict(extra_context or {})
        if request.user.is_superuser:
            dashboard = dashboard_payload(request.user, request.GET.get("period"))
            overview = dashboard["order_overview"]
            context.update(
                dashboard=dashboard,
                dashboard_period=dashboard["period"],
                dashboard_chart={key: dashboard[key] for key in ("chart", "revenue", "orders")},
                dashboard_pipeline_max=max(
                    1, *(overview[key] for key in ("pending", "processing", "shipped", "delivered"))
                ),
                dashboard_recent_activity=AuditEvent.objects.all()[:4],
            )
            return super().index(request, extra_context=context)

        if request.user.has_perm("catalog.view_product") or request.user.has_perm(
            "catalog.change_product"
        ):
            context["product_summary"] = Product.objects.with_selling_price().aggregate(
                total=Count("pk"),
                active=Count("pk", filter=Q(is_active=True)),
                inactive=Count("pk", filter=Q(is_active=False)),
                on_sale=Count("pk", filter=Q(display_on_sale=True)),
            )
            context["recent_products"] = (
                Product.objects.select_related("category")
                .prefetch_related("variants")
                .order_by("-pk")[:5]
            )
        return TemplateResponse(
            request,
            "retail_admin/worker_index.html",
            {**self.each_context(request), **context, "title": "Dashboard"},
        )


site = RetailAdminSite(name="admin")
