from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q, Sum
from django.db.models.fields.json import KT
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse

from catalog.schedule import ScheduleForm
from checkout.fulfilment import ORDER_STATUSES
from checkout.models import Coupon, Order
from config.admin import site
from config.admin_lists import status_counts, status_filter, status_stats

# Orders that never went ahead still count as uses, but not as sales or money given away.
NOT_SOLD = Q(status__in=["cancelled", "rejected"])


def coupon_usage():
    """Every coupon with its use on orders, including codes that were deleted since."""
    usage = {
        row["code"]: row
        for row in Order.objects.with_coupon()
        .order_by()
        .values(code=KT("coupon_snapshot__code"))
        .annotate(
            uses=Count("pk"),
            not_sold=Count("pk", filter=NOT_SOLD),
            discount=Sum("coupon_discount", filter=~NOT_SOLD, default=0),
            sales=Sum("total", filter=~NOT_SOLD, default=0),
            last_used=Max("created_at"),
            title=Max(KT("coupon_snapshot__title")),
        )
    }
    unused = {"uses": 0, "not_sold": 0, "discount": 0, "sales": 0, "last_used": None}
    rows = [
        {**usage.pop(coupon.code, unused), "code": coupon.code, "coupon": coupon}
        for coupon in Coupon.objects.all()
    ]
    rows += usage.values()
    for row in rows:
        row["counted"] = row["uses"] - row["not_sold"]
    rows.sort(
        key=lambda row: (
            not ("coupon" in row and row["coupon"].is_live),
            -row["uses"],
            row["code"],
        )
    )
    return rows


def use_counts(codes):
    """How many orders count towards the limits of each coupon."""
    return dict(
        Order.objects.coupon_uses()
        .order_by()
        .values_list(KT("coupon_snapshot__code"))
        .filter(coupon_snapshot__code__in=codes)
        .annotate(Count("pk"))
    )


class CouponForm(ScheduleForm):
    class Meta:
        model = Coupon
        fields = (
            "code",
            "title",
            "description",
            "discount_percent",
            "is_active",
            "starts_at",
            "ends_at",
            "usage_limit",
            "customer_limit",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "is_active": forms.CheckboxInput(attrs={"role": "switch", "class": "coupon-switch"}),
        }

    def clean_code(self):
        return self.cleaned_data["code"].upper()


@admin.register(Coupon, site=site)
class CouponAdmin(admin.ModelAdmin):
    form = CouponForm
    change_list_template = "admin/checkout/coupon/change_list.html"
    change_form_template = "admin/checkout/coupon/change_form.html"
    list_display = ("code", "title", "discount_percent", "is_active")
    list_filter = ("is_active",)
    search_fields = ("code", "title", "description")
    list_per_page = 25
    actions = None
    fieldsets = (
        ("Coupon", {"fields": ("code", "title", "description")}),
        ("Discount", {"fields": ("discount_percent", "is_active", "starts_at", "ends_at")}),
        ("Usage limits", {"fields": ("usage_limit", "customer_limit")}),
    )

    def get_urls(self):
        return [
            path(
                "performance/",
                self.admin_site.admin_view(self.performance_view),
                name="checkout_coupon_performance",
            ),
        ] + super().get_urls()

    def performance_view(self, request):
        can_view_orders = request.user.has_perm("checkout.view_order") or request.user.has_perm(
            "checkout.change_order"
        )
        if not (self.has_view_permission(request) and can_view_orders):
            raise PermissionDenied
        rows = coupon_usage()
        code = request.GET.get("code", "")
        if code and not any(row["code"] == code for row in rows):
            raise Http404
        orders = Order.objects.with_coupon()
        if code:
            orders = orders.filter(coupon_snapshot__code=code)
        order_page = Paginator(orders, 20).get_page(request.GET.get("page"))
        for order in order_page:
            order.status_label = ORDER_STATUSES.get(
                order.status, order.status.replace("_", " ").title()
            )
        return TemplateResponse(
            request,
            "admin/checkout/coupon/performance.html",
            {
                **self.admin_site.each_context(request),
                "title": "Coupon performance",
                "coupon_page": Paginator(rows, 20).get_page(request.GET.get("coupons")),
                "order_page": order_page,
                "selected_code": code,
                "coupon_codes": sorted(row["code"] for row in rows if row["uses"]),
                "stats": {
                    "active": sum("coupon" in row and row["coupon"].is_live for row in rows),
                    "coupons": sum("coupon" in row for row in rows),
                    **{
                        key: sum(row[key] for row in rows)
                        for key in ("uses", "counted", "not_sold", "discount", "sales")
                    },
                },
            },
        )

    def changelist_view(self, request, extra_context=None):
        # An empty status filter means all coupons, not an exact match on an empty string.
        if request.GET.get("is_active__exact") == "":
            params = request.GET.copy()
            del params["is_active__exact"]
            return redirect(reverse("admin:checkout_coupon_changelist", query=params))
        response = super().changelist_view(
            request,
            {
                **(extra_context or {}),
                "title": "Coupons",
                "list_filters": [status_filter(request)],
                "list_stats": status_stats(request, status_counts(Coupon.objects.all())),
                "has_change_permission": self.has_change_permission(request),
                "has_delete_permission": self.has_delete_permission(request),
            },
        )
        if "cl" in (getattr(response, "context_data", None) or {}):
            coupons = response.context_data["cl"].result_list
            uses = use_counts([coupon.code for coupon in coupons])
            for coupon in coupons:
                coupon.uses = uses.get(coupon.code, 0)
        return response

    def render_change_form(self, request, context, *args, **kwargs):
        if coupon := context.get("original"):
            context["coupon_uses"] = use_counts([coupon.code]).get(coupon.code, 0)
        return super().render_change_form(request, context, *args, **kwargs)
