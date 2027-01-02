from urllib.parse import urlsplit

from django import forms
from django.contrib import admin
from django.urls import Resolver404, resolve

from catalog.models import Deal, DealSettings
from catalog.schedule import ScheduleForm
from checkout.models import Coupon
from config.admin import site
from config.admin_lists import drop_blank_filters, status_counts, status_filter, status_stats
from notifications.models import Campaign
from notifications.push import push_ready
from notifications.services import email_ready, marketing_customers, send_soon

SWITCHES = ("show_popup", "send_push", "send_email", "is_active")


class CouponChoice(forms.ModelChoiceField):
    def label_from_instance(self, coupon):
        return f"{coupon.code}, {coupon.percent_label} off ({coupon.schedule_state})"


class DealChoice(forms.ModelChoiceField):
    def label_from_instance(self, deal):
        return f"{deal.name} ({deal.schedule_state})"


class CampaignForm(ScheduleForm):
    coupon = CouponChoice(
        Coupon.objects.all(),
        required=False,
        empty_label="No coupon",
        help_text="Shows the code with a copy button. The campaign stops when the coupon ends.",
    )
    deal = DealChoice(
        Deal.objects.all(),
        required=False,
        label="Bundle deal",
        empty_label="No bundle deal",
        help_text="The button opens this deal. The campaign stops when the deal ends.",
    )

    class Meta:
        model = Campaign
        fields = (
            "title",
            "message",
            "coupon",
            "deal",
            "button_label",
            "link",
            "show_popup",
            "audience",
            "send_push",
            "send_email",
            "is_active",
            "starts_at",
            "ends_at",
        )
        widgets = {
            "message": forms.Textarea(attrs={"rows": 3}),
            **{
                name: forms.CheckboxInput(attrs={"role": "switch", "class": "coupon-switch"})
                for name in SWITCHES
            },
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, ready, people in (
            ("send_push", push_ready(), "marketing_push"),
            ("send_email", email_ready(), "marketing_email"),
        ):
            # Workers who may only look at campaigns get a form without fields.
            if name not in self.fields:
                continue
            field = self.fields[name]
            if self.instance.sent_at:
                # A campaign is sent once. Another message needs another campaign.
                field.disabled = True
                field.help_text = "Already sent. Create a new campaign to send another message."
            elif not ready and not getattr(self.instance, name):
                field.disabled = True
                field.help_text = "Not set up on the server yet."
            else:
                total = marketing_customers(people).count()
                field.help_text = (
                    f"Sent once, when the campaign starts. {total} "
                    f"{'customer has' if total == 1 else 'customers have'} agreed to this."
                )

    def clean_link(self):
        link = self.cleaned_data["link"]
        try:
            resolve(urlsplit(link).path)
        except Resolver404:
            raise forms.ValidationError("This website has no such page.") from None
        return link

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("is_active"):
            return cleaned
        for name in ("coupon", "deal"):
            item = cleaned.get(name)
            if item and item.schedule_state in ("Inactive", "Ended"):
                self.add_error(
                    name,
                    f"This {name} is {item.schedule_state.lower()}. "
                    "Choose another one, or turn this campaign off.",
                )
        if cleaned.get("deal") and not DealSettings.is_enabled():
            self.add_error("deal", "Bundle deals are turned off on the Deal of the Week page.")
        return cleaned


@admin.register(Campaign, site=site)
class CampaignAdmin(admin.ModelAdmin):
    form = CampaignForm
    change_list_template = "admin/notifications/campaign/change_list.html"
    change_form_template = "admin/notifications/campaign/change_form.html"
    list_display = ("title", "is_active")
    list_filter = ("is_active",)
    list_select_related = ("coupon", "deal")
    search_fields = ("title", "message", "coupon__code", "deal__name")
    list_per_page = 25
    actions = None

    def changelist_view(self, request, extra_context=None):
        drop_blank_filters(request)
        return super().changelist_view(
            request,
            {
                **(extra_context or {}),
                "title": "Campaigns",
                "list_filters": [status_filter(request)],
                "list_stats": status_stats(request, status_counts(Campaign.objects.all())),
                "has_change_permission": self.has_change_permission(request),
                "has_delete_permission": self.has_delete_permission(request),
            },
        )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # One that starts later is picked up by the command that runs every minute.
        send_soon()
