from django import forms
from django.contrib import admin
from django.shortcuts import redirect
from django.urls import reverse

from checkout.models import Coupon
from config.admin import site


class CouponForm(forms.ModelForm):
    class Meta:
        model = Coupon
        fields = ("code", "title", "description", "discount_percent", "is_active")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "is_active": forms.CheckboxInput(attrs={"role": "switch"}),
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
        ("Discount", {"fields": ("discount_percent", "is_active")}),
    )

    def changelist_view(self, request, extra_context=None):
        # An empty status filter means all coupons, not an exact match on an empty string.
        if request.GET.get("is_active__exact") == "":
            params = request.GET.copy()
            del params["is_active__exact"]
            return redirect(reverse("admin:checkout_coupon_changelist", query=params))
        return super().changelist_view(request, {**(extra_context or {}), "title": "Coupons"})
