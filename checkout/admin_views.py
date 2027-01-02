"""Order tracking inside the existing retailer administration workspace."""

import csv
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.core.validators import MinValueValidator
from django.db import IntegrityError, transaction
from django.db.models import CharField, Count, Q, Sum, Value, prefetch_related_objects
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Concat, Replace, TruncDate
from django.http import FileResponse, Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from access.audit import record
from access.models import AuditEvent
from catalog.models import StorefrontSettings
from checkout.fulfilment import (
    FAILED_ORDER_STATUSES,
    NOT_SOLD_STATUSES,
    ORDER_STATUSES,
    PRE_DISPATCH_CANCELLATION_STATUSES,
    STATUS_PATHS,
    fulfillment_steps,
)
from checkout.labels import ADDRESS_FIELDS, LabelForm, label_pdf, label_preview
from checkout.models import DeliveryPolicy, Order, order_quantity_summary
from checkout.receipts import receipt_details, receipt_pdf
from checkout.services import (
    CheckoutError,
    restore_cancelled_order_inventory,
    restore_rejected_order_inventory,
    restore_returned_order_inventory,
)
from config.admin import site
from notifications.services import order_changed

ORDER_SECTIONS = {
    "overview": ("Orders overview", "Everything happening across your store, at a glance."),
    "all": ("All orders", "Search, filter and manage every customer order in one place."),
    "fulfillment": ("Fulfillment", "Confirm orders and keep picking and packing moving."),
    "delivery": ("Delivery center", "Track dispatches, pickups and completed deliveries."),
    "payments": ("Payments & COD", "Keep cash collection separate from fulfillment."),
    "attention": ("Needs attention", "Review addresses and orders needing follow-up."),
    "reports": ("Order reports", "Order volume, fulfillment and recorded payments."),
}
DISTANCE_REVIEW = Q(status="delivery_review") | Q(
    status="placed",
    delivery_method="delivery",
    policy_snapshot__distance_verification="manual",
    policy_snapshot__delivery_radius_km__isnull=False,
) & ~Q(policy_snapshot__delivery_radius_km=None)
QUEUE_FILTERS = {
    "fulfillment": Q(
        status__in=["placed", "confirmed", "processing", "ready_for_dispatch", "ready_for_pickup"]
    ),
    "delivery": Q(
        status__in=[
            "ready_for_pickup",
            "shipped",
            "delivered",
            "returned",
            "collected",
            "complete",
            *FAILED_ORDER_STATUSES,
        ]
    ),
    "payments": Q(payment_status="unpaid") & ~Q(status__in=NOT_SOLD_STATUSES),
    "attention": DISTANCE_REVIEW | Q(status__in=FAILED_ORDER_STATUSES | {"cancelled", "rejected"}),
}
STORE_TIMEZONE = ZoneInfo("Asia/Karachi")


class OrderFilters(forms.Form):
    q = forms.CharField(required=False, max_length=100, label="Search orders")
    start = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_mode = forms.ChoiceField(
        required=False, choices=[("range", "Custom date range"), ("single", "Specific date")]
    )
    on = forms.DateField(
        required=False, label="Specific date", widget=forms.DateInput(attrs={"type": "date"})
    )
    quick = forms.ChoiceField(
        required=False,
        choices=[
            ("all", "All time"),
            ("today", "Today"),
            ("7", "Last 7 days"),
            ("30", "Last 30 days"),
            ("custom", "Custom"),
        ],
        widget=forms.HiddenInput,
    )
    status = forms.ChoiceField(
        required=False, choices=[("", "All statuses"), *ORDER_STATUSES.items()]
    )
    fulfillment = forms.ChoiceField(
        required=False,
        choices=[("", "All fulfillment"), ("delivery", "Delivery"), ("pickup", "Store pickup")],
    )
    payment = forms.ChoiceField(
        required=False, choices=[("", "All payments"), ("unpaid", "Unpaid"), ("paid", "Paid")]
    )

    def clean(self):
        values = super().clean()
        if values.get("date_mode") == "single":
            if not values.get("on"):
                self.add_error("on", "Choose a specific date.")
            values["start"] = values["end"] = values.get("on")
        elif values.get("start") and values.get("end") and values["start"] > values["end"]:
            raise forms.ValidationError("The end date must be on or after the start date.")
        return values


class OrderStatusForm(forms.Form):
    expected_status = forms.CharField(widget=forms.HiddenInput)
    expected_status_event = forms.IntegerField(required=False, widget=forms.HiddenInput)
    status = forms.ChoiceField(label="Update status to", choices=())
    distance_verified = forms.BooleanField(
        required=False, label="I verified this address is within the allowed driving distance."
    )
    confirm_cancellation = forms.BooleanField(
        required=False,
        label="I confirm that I want to cancel this order.",
        widget=forms.CheckboxInput(attrs={"role": "switch"}),
    )

    goods_received = forms.BooleanField(
        required=False,
        initial=False,
        label="I confirm the store received all goods from this order.",
        widget=forms.CheckboxInput(attrs={"role": "switch"}),
    )
    cancellation_reason = forms.CharField(
        required=False,
        label="Reason for cancellation",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, order, **kwargs):
        super().__init__(*args, **kwargs)
        path = STATUS_PATHS.get(order.delivery_method, [])
        current = "placed" if order.status == "delivery_review" else order.status
        next_status = (
            path[path.index(current) + 1 : path.index(current) + 2] if current in path else []
        )
        self.recommended_status = ORDER_STATUSES[next_status[0]] if next_status else ""
        awaiting_confirmation = order.status in {"placed", "delivery_review"}
        can_cancel = (
            not awaiting_confirmation and order.status in PRE_DISPATCH_CANCELLATION_STATUSES
        )
        if order.payment_status == "unpaid" and (order.delivery_method, order.status) in {
            ("delivery", "shipped"),
            ("delivery", "failed"),
            ("pickup", "pickup_failed"),
        }:
            can_cancel = True
        if can_cancel:
            next_status.append("cancelled")
        if awaiting_confirmation:
            next_status.append("rejected")
        if order.delivery_method == "delivery" and order.status == "shipped":
            next_status.append("returned")
        alternate = {
            ("delivery", "shipped"): "failed",
            ("delivery", "failed"): "shipped",
            ("pickup", "ready_for_pickup"): "pickup_failed",
            ("pickup", "pickup_failed"): "ready_for_pickup",
        }.get((order.delivery_method, order.status))
        if alternate and order.status in FAILED_ORDER_STATUSES:
            next_status.insert(0, alternate)
        elif alternate:
            next_status.append(alternate)
        requires_goods_received = order.delivery_method == "delivery" and (
            (order.status == "shipped" and "returned" in next_status)
            or (order.status in {"shipped", "failed"} and "cancelled" in next_status)
        )
        if not requires_goods_received:
            del self.fields["goods_received"]
        if "cancelled" not in next_status:
            del self.fields["confirm_cancellation"]
            del self.fields["cancellation_reason"]
        action_labels = {}
        if awaiting_confirmation:
            action_labels = {"confirmed": "Confirm order", "rejected": "Reject order"}
        elif order.status == "failed":
            action_labels["shipped"] = "Retry delivery"
        elif order.status == "pickup_failed":
            action_labels["ready_for_pickup"] = "Make ready for pickup again"
        self.fields["status"].choices = [
            (value, action_labels.get(value, ORDER_STATUSES[value])) for value in next_status
        ]
        self.fields["expected_status"].initial = order.status
        if not order.needs_distance_review:
            del self.fields["distance_verified"]

    def clean(self):
        cleaned_data = super().clean()
        next_status = cleaned_data.get("status")
        if next_status == "cancelled":
            if not cleaned_data.get("confirm_cancellation"):
                self.add_error(
                    "confirm_cancellation", "Confirm that you want to cancel this order."
                )
            if not cleaned_data.get("cancellation_reason", "").strip():
                self.add_error("cancellation_reason", "Enter the reason for cancellation.")
        if (
            "goods_received" in self.fields
            and next_status in {"cancelled", "returned"}
            and not cleaned_data.get("goods_received")
        ):
            self.add_error(
                "goods_received",
                "Confirm the store received all goods before restocking this order.",
            )
        if (
            self.fields.get("distance_verified")
            and next_status == "confirmed"
            and not cleaned_data.get("distance_verified")
        ):
            self.add_error(
                "distance_verified",
                "Verify the delivery address before accepting this order.",
            )
        return cleaned_data


class CashCollectionForm(forms.Form):
    expected_payment_status = forms.CharField(widget=forms.HiddenInput, initial="unpaid")
    confirmed = forms.BooleanField(label="I confirm this payment was received.")


class InternalNoteForm(forms.Form):
    note = forms.CharField(
        label="Private team note",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Instructions for your team…"}),
    )


class OrderSettingsForm(forms.ModelForm):
    expected_revision = forms.CharField(required=False, widget=forms.HiddenInput)
    allowed_cities = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="One city per line. Leave blank for unrestricted delivery.",
    )

    class Meta:
        model = DeliveryPolicy
        fields = [
            "enabled",
            "cash_on_delivery",
            "bank_transfer_enabled",
            "bank_name",
            "bank_account_title",
            "bank_account_number",
            "bank_iban",
            "bank_instructions",
            "minimum_order",
            "delivery_fee",
            "free_delivery_threshold",
            "tax_rate",
            "delivery_enabled",
            "pickup_enabled",
            "pickup_fee",
            "pickup_minimum_order",
            "allowed_cities",
            "origin_latitude",
            "origin_longitude",
            "delivery_radius_km",
            "return_address",
        ]
        labels = {
            "enabled": "Enable checkout",
            "cash_on_delivery": "Allow cash on delivery / pickup",
            "bank_transfer_enabled": "Allow bank transfer",
            "bank_name": "Bank name",
            "bank_account_title": "Account title",
            "bank_account_number": "Account number",
            "bank_iban": "IBAN (optional)",
            "bank_instructions": "Transfer instructions (optional)",
            "minimum_order": "Minimum delivery order (PKR)",
            "delivery_fee": "Delivery fee (PKR)",
            "free_delivery_threshold": "Free delivery from (PKR)",
            "tax_rate": "Added tax (%)",
            "delivery_enabled": "Enable home delivery",
            "pickup_enabled": "Enable store pickup",
            "pickup_fee": "Pickup fee (PKR)",
            "pickup_minimum_order": "Minimum pickup order (PKR)",
            "return_address": "Default return address",
        }
        help_texts = {
            "free_delivery_threshold": "Leave blank to disable the free-delivery promotion.",
            "bank_transfer_enabled": (
                "Customers choosing bank transfer see the bank details below and must "
                "enter a transaction ID before placing the order."
            ),
            "bank_instructions": (
                "Shown below the bank details on checkout, for example payment steps "
                "or cut-off times."
            ),
            "delivery_radius_km": (
                "Driving-distance limit in km. Addresses are checked manually "
                "until a routing provider is configured."
            ),
            "return_address": (
                "Optional override for new delivery labels. Leave blank to use the store address "
                "from Settings > Storefront details & policies. "
                "Saved labels keep their own return address for reprints."
            ),
        }
        widgets = {
            "return_address": forms.Textarea(attrs={"rows": 3}),
            "bank_instructions": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["allowed_cities"] = "\n".join(self.instance.allowed_cities or [])
        self.initial["expected_revision"] = (
            self.instance.updated_at.isoformat() if self.instance.updated_at else ""
        )
        for name in ("delivery_fee", "minimum_order", "free_delivery_threshold"):
            self.fields[name].validators.append(MinValueValidator(0))
            self.fields[name].widget.attrs["min"] = 0
        for name, field in self.fields.items():
            if isinstance(field, forms.BooleanField):
                field.widget.attrs.update({"role": "switch", "class": "orders-boolean-switch"})
            if field.help_text and self.auto_id:
                help_id = f"{self.auto_id % name}_helptext"
                field.widget.attrs.setdefault("aria-describedby", help_id)

    def clean_allowed_cities(self):
        cities = list(
            dict.fromkeys(
                city.strip()
                for city in self.cleaned_data["allowed_cities"].replace(",", "\n").splitlines()
                if city.strip()
            )
        )
        if any(len(city) > 100 for city in cities):
            raise forms.ValidationError("City names must be 100 characters or fewer.")
        return cities


def _can_view(user):
    return user.has_perm("checkout.view_order") or user.has_perm("checkout.change_order")


def _filtered_orders(request, section):
    if section not in ORDER_SECTIONS:
        raise Http404
    params = request.GET.copy()
    quick = params.get("quick", "")
    today = timezone.localdate(timezone=STORE_TIMEZONE)
    if quick in {"all", "today", "7", "30"}:
        params["date_mode"] = "range"
        params.pop("on", None)
        params["start"] = (
            ""
            if quick == "all"
            else str(today - timedelta(days=0 if quick == "today" else int(quick) - 1))
        )
        params["end"] = "" if quick == "all" else str(today)
    form = OrderFilters(params)
    orders = Order.objects.all()
    if not form.is_valid():
        return form, orders.none()
    values = form.cleaned_data
    if values["start"]:
        orders = orders.filter(
            created_at__gte=datetime.combine(values["start"], time.min, STORE_TIMEZONE)
        )
    if values["end"]:
        orders = orders.filter(
            created_at__lte=datetime.combine(values["end"], time.max, STORE_TIMEZONE)
        )
    if values["q"]:
        term = values["q"]
        orders = orders.alias(
            reference=Replace(Cast("public_id", CharField()), Value("-"), Value("")),
            customer_name=Concat(
                KT("contact__first_name"),
                Value(" "),
                KT("contact__last_name"),
                output_field=CharField(),
            ),
        )
        # Phones are stored like +923011112222, but staff type them like 0301 1112222.
        phone = re.sub(r"[ ().+-]", "", term).lstrip("0")
        orders = orders.filter(
            Q(
                reference__icontains=term.upper()
                .removeprefix("SHR-")
                .removeprefix("ZLY-")
                .replace("-", "")
            )
            | Q(customer_name__icontains=term)
            | Q(contact__email__icontains=term)
            | (Q(contact__phone__icontains=phone) if phone.isdecimal() else Q())
            | Q(address__city__icontains=term)
            | Q(coupon_snapshot__code__icontains=term)
        )
    for field, name in (
        ("status", "status"),
        ("delivery_method", "fulfillment"),
        ("payment_status", "payment"),
    ):
        if values[name]:
            orders = orders.filter(**{field: values[name]})
    return form, orders


def _order_summary(orders):
    # Keep the count alias separate from the price field used by the sums.
    counts = orders.aggregate(
        order_count=Count("pk"),
        awaiting=Count("pk", filter=Q(status="placed")),
        processing=Count("pk", filter=Q(status="processing")),
        ready=Count("pk", filter=Q(status="ready_for_pickup")),
        shipped=Count("pk", filter=Q(status="shipped")),
        fulfilled=Count("pk", filter=Q(status__in=["delivered", "collected", "complete"])),
        paid=Count("pk", filter=Q(payment_status="paid")),
        unpaid=Count(
            "pk",
            filter=Q(payment_status="unpaid") & ~Q(status__in=NOT_SOLD_STATUSES),
        ),
        review=Count("pk", filter=DISTANCE_REVIEW),
        failed=Count("pk", filter=Q(status__in=FAILED_ORDER_STATUSES)),
        cancelled=Count("pk", filter=Q(status="cancelled")),
        cod=Count("pk", filter=Q(payment_method="cod")),
        amount=Sum("total", filter=~Q(status__in=NOT_SOLD_STATUSES), default=Decimal("0.00")),
        coupon_discount=Sum(
            "coupon_discount", filter=~Q(status__in=NOT_SOLD_STATUSES), default=Decimal("0.00")
        ),
        unpaid_amount=Sum(
            "total",
            filter=Q(payment_status="unpaid") & ~Q(status__in=NOT_SOLD_STATUSES),
            default=Decimal("0.00"),
        ),
        paid_amount=Sum("total", filter=Q(payment_status="paid"), default=Decimal("0.00")),
    )
    counts["total"] = counts.pop("order_count")
    return counts


def _order_queue(orders, section, payment):
    queue = QUEUE_FILTERS.get(section, Q())
    if section == "payments" and payment == "paid":
        queue = Q(payment_status="paid") & ~Q(status__in=NOT_SOLD_STATUSES)
    return orders.filter(queue)


@require_GET
def orders_dashboard(request, section="all"):
    if not _can_view(request.user):
        raise PermissionDenied
    form, all_orders = _filtered_orders(request, section)
    counts = _order_summary(all_orders)
    orders = _order_queue(all_orders, section, form.cleaned_data.get("payment"))
    table_orders = orders
    if section == "overview":
        today = timezone.localdate(timezone=STORE_TIMEZONE)
        table_orders = orders.filter(
            created_at__gte=datetime.combine(today, time.min, STORE_TIMEZONE),
            created_at__lt=datetime.combine(today + timedelta(days=1), time.min, STORE_TIMEZONE),
        )
    page = Paginator(
        table_orders.prefetch_related("items"), 5 if section == "overview" else 20
    ).get_page(request.GET.get("page"))
    for order in page:
        order.status_label = ORDER_STATUSES.get(
            order.status, order.status.replace("_", " ").title()
        )
        order.item_quantity_summary = order_quantity_summary(order.items.all())
    params = request.GET.copy()
    params.pop("page", None)
    params.pop("order", None)
    params.pop("section", None)
    export_params = params.copy()
    export_params["section"] = section
    presets = {"all": "All time", "today": "Today", "7": "Last 7 days", "30": "Last 30 days"}
    quick = params.get("quick")
    if quick not in presets:
        dated = any(params.get(name) for name in ("start", "end", "on"))
        quick = "custom" if dated else "all"
    quick_ranges = []
    for value, label in presets.items():
        quick_params = params.copy()
        quick_params["quick"] = value
        quick_ranges.append(
            {
                "label": label,
                "query": quick_params.urlencode(),
                "active": quick == value,
            }
        )
    filter_chips = []
    if form.is_valid():
        values = form.cleaned_data
        dates = ""
        if quick == "custom":
            start, end = (
                date_format(values[name], "j M Y") if values[name] else ""
                for name in ("start", "end")
            )
            if start and end:
                dates = start if start == end else f"{start} to {end}"
            else:
                dates = f"From {start}" if start else f"Until {end}"
        elif quick != "all":
            dates = presets[quick]
        for names, label in (
            (("q",), values["q"] and f"Search: {values['q']}"),
            (("quick", "date_mode", "start", "end", "on"), dates),
            *(
                ((name,), values[name] and dict(form.fields[name].choices)[values[name]])
                for name in ("status", "fulfillment", "payment")
            ),
        ):
            if label:
                others = params.copy()
                for name in names:
                    others.pop(name, None)
                filter_chips.append({"label": label, "url": f"{request.path}?{others.urlencode()}"})
    activity = []
    if section in {"overview", "reports"}:
        end = form.cleaned_data.get("end") if form.is_valid() else None
        end = end or timezone.localdate(timezone=STORE_TIMEZONE)
        start = end - timedelta(days=min(11, end.toordinal() - 1))
        if form.is_valid() and form.cleaned_data.get("start"):
            start = max(start, form.cleaned_data["start"])
        daily = {
            row["day"]: row
            for row in orders.filter(
                created_at__range=(
                    datetime.combine(start, time.min, STORE_TIMEZONE),
                    datetime.combine(end, time.max, STORE_TIMEZONE),
                )
            )
            .annotate(day=TruncDate("created_at", tzinfo=STORE_TIMEZONE))
            .values("day")
            .annotate(total=Count("pk"), paid=Count("pk", filter=Q(payment_status="paid")))
            .order_by()
        }
        maximum = max((row["total"] for row in daily.values()), default=1) or 1
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            row = daily.get(day, {"total": 0, "paid": 0})
            activity.append(
                {
                    "day": day,
                    "total": row["total"],
                    "paid": row["paid"],
                    "height": round(row["total"] / maximum * 100),
                    "paid_height": round(row["paid"] / maximum * 100),
                }
            )
    pipeline = [
        {
            "label": label,
            "count": counts[key],
            "percent": round(counts[key] / max(counts["total"], 1) * 100),
        }
        for key, label in [
            ("awaiting", "New orders"),
            ("processing", "Processing"),
            ("ready", "Ready for pickup"),
            ("shipped", "Out for delivery"),
            ("fulfilled", "Delivered / collected"),
        ]
    ]
    return TemplateResponse(
        request,
        "retail_admin/orders.html",
        {
            **site.each_context(request),
            "title": ORDER_SECTIONS[section][0],
            "section": section,
            "description": ORDER_SECTIONS[section][1],
            "filters": form,
            "order_page": page,
            "filter_query": params.urlencode(),
            "export_query": export_params.urlencode(),
            "filter_chips": filter_chips,
            "filter_count": len(filter_chips) - bool(params.get("q")) if filter_chips else 0,
            "order_counts": counts,
            "quick_ranges": quick_ranges,
            "activity": activity,
            "pipeline": pipeline,
            "can_change_orders": request.user.has_perm("checkout.change_order"),
        },
    )


def _latest_order_status_event(order):
    return (
        AuditEvent.objects.filter(
            module="checkout.order", target_id=str(order.pk), action="status_change"
        )
        .values_list("pk", flat=True)
        .first()
    )


def _detail_context(request, order, form=None, payment_form=None, note_form=None):
    prefetch_related_objects([order], "items__variant__photos")
    receipt = receipt_details(order)
    for item in receipt["items"]:
        photo = item.variant.primary_photo if item.variant else None
        item.image_url = reverse("public-product-photo", args=[photo.pk]) if photo else ""
    status_form = form if form is not None else OrderStatusForm(order=order)
    events = list(
        AuditEvent.objects.filter(
            module="checkout.order",
            target_id=str(order.pk),
            action__in=[
                "status_change",
                "order_placed",
                "cash_collected",
                "internal_note",
                "shipping_details_change",
            ],
        ).order_by("-occurred_at", "-pk")[:50]
    )
    if form is None:
        revision = next((event.pk for event in events if event.action == "status_change"), None)
        if revision is None and len(events) == 50:
            revision = _latest_order_status_event(order)
        status_form.fields["expected_status_event"].initial = revision
    for event in events:
        if event.action == "order_placed" or (order.user_id and event.actor_id == order.user_id):
            name = f"{order.contact.get('first_name', '')} {order.contact.get('last_name', '')}"
            event.actor_label = f"{name.strip()} ({'customer' if event.actor_id else 'guest'})"
        else:
            event.actor_label = event.actor_name or "Store staff"
        event.summary = (
            (
                "Status: "
                + ORDER_STATUSES.get(event.details.get("to"), str(event.details.get("to", "")))
            )
            if event.action in {"status_change", "order_placed"}
            else "Cash payment collected"
            if event.action == "cash_collected"
            else "Payment confirmed"
            if event.action == "payment_confirmed"
            else (
                "Delivery address corrected"
                if event.details.get("delivery_address")
                else "Delivery label details updated"
            )
            if event.action == "shipping_details_change"
            else "Private note added"
        )
        if (
            event.action == "status_change"
            and event.details.get("to") == "cancelled"
            and event.details.get("reason")
        ):
            event.summary += f" - Reason: {event.details['reason']}"
    return {
        **site.each_context(request),
        "title": order.number,
        "order": order,
        "receipt": receipt,
        "status_label": (
            ORDER_STATUSES["delivery_review"]
            if order.needs_distance_review
            else ORDER_STATUSES.get(order.status, order.status.replace("_", " ").title())
        ),
        "status_form": status_form,
        "payment_form": payment_form if payment_form is not None else CashCollectionForm(),
        "note_form": note_form if note_form is not None else InternalNoteForm(),
        "can_change_orders": request.user.has_perm("checkout.change_order"),
        "can_collect_cash": request.user.has_perm("checkout.change_order")
        and order.payment_method in {"cod", "bank_transfer"}
        and order.payment_status == "unpaid"
        and order.status not in NOT_SOLD_STATUSES,
        "order_activity": events,
        "can_update_order": request.user.has_perm("checkout.change_order")
        and bool(status_form.fields["status"].choices),
        "progress": fulfillment_steps(
            order,
            {
                event.details.get("to"): event.occurred_at
                for event in reversed(events)
                if event.action == "status_change"
            },
            next(
                (
                    event.details.get("from")
                    for event in events
                    if event.action == "status_change" and event.details.get("to") == order.status
                ),
                None,
            ),
        ),
    }


@require_GET
def order_detail(request, object_id):
    if not _can_view(request.user):
        raise PermissionDenied
    order = get_object_or_404(Order, public_id=object_id)
    return TemplateResponse(
        request, "retail_admin/order_detail_page.html", _detail_context(request, order)
    )


@require_POST
@transaction.atomic
def order_status(request, object_id):
    if not request.user.has_perm("checkout.change_order"):
        raise PermissionDenied
    order = get_object_or_404(Order.objects.select_for_update(), public_id=object_id)
    form = OrderStatusForm(request.POST, order=order)
    valid = form.is_valid()
    stale = form.cleaned_data.get("expected_status") != order.status
    if valid and not stale and "expected_status_event" in request.POST:
        stale = form.cleaned_data["expected_status_event"] != _latest_order_status_event(order)
    if stale:
        form.add_error(
            None, "This order changed since you opened it. Reload its details before updating."
        )
    if valid and not stale:
        previous = order.status
        next_status = form.cleaned_data["status"]
        restock = {
            "cancelled": restore_cancelled_order_inventory,
            "rejected": restore_rejected_order_inventory,
            "returned": restore_returned_order_inventory,
        }.get(next_status)
        if restock:
            try:
                restock(order, actor=request.user)
            except CheckoutError as error:
                form.add_error(None, str(error))
                return TemplateResponse(
                    request,
                    "retail_admin/order_detail_page.html",
                    _detail_context(request, order, form),
                    status=409,
                )
        order.status = next_status
        order.save(update_fields=["status"])
        record(
            "status_change",
            "checkout.order",
            order.pk,
            details={
                "from": previous,
                "to": order.status,
                **(
                    {"distance_verified": bool(form.cleaned_data.get("distance_verified"))}
                    if next_status == "confirmed" and "distance_verified" in form.cleaned_data
                    else {}
                ),
                **(
                    {"goods_received": True}
                    if next_status in {"cancelled", "returned"}
                    and form.cleaned_data.get("goods_received")
                    else {}
                ),
                **(
                    {
                        "cancellation_confirmed": True,
                        "reason": form.cleaned_data["cancellation_reason"],
                    }
                    if next_status == "cancelled"
                    else {}
                ),
                **({"inventory_restored": True} if restock else {}),
            },
            request=request,
        )
        order_changed(order)
        messages.success(request, f"{order.number} updated to {ORDER_STATUSES[order.status]}.")
        return redirect("admin:order-detail", object_id=order.public_id)
    return TemplateResponse(
        request,
        "retail_admin/order_detail_page.html",
        _detail_context(request, order, form),
        status=409 if stale else 400,
    )


@require_POST
@transaction.atomic
def order_payment(request, object_id):
    if not request.user.has_perm("checkout.change_order"):
        raise PermissionDenied
    order = get_object_or_404(Order.objects.select_for_update(), public_id=object_id)
    form = CashCollectionForm(request.POST)
    valid = form.is_valid()
    stale = form.cleaned_data.get("expected_payment_status") != order.payment_status
    if stale:
        form.add_error(None, "Payment changed since you opened this order. Reload its details.")
    if (
        order.payment_method not in {"cod", "bank_transfer"}
        or order.payment_status != "unpaid"
        or order.status in NOT_SOLD_STATUSES
    ):
        form.add_error(None, "Only an unpaid order can be marked as paid here.")
    if valid and not form.errors:
        order.payment_status = "paid"
        order.save(update_fields=["payment_status"])
        action = "cash_collected" if order.payment_method == "cod" else "payment_confirmed"
        record(
            action,
            "checkout.order",
            order.pk,
            details={
                "from": "unpaid",
                "to": "paid",
                "amount": str(order.total),
                "payment_method": order.payment_method,
            },
            request=request,
        )
        messages.success(request, f"Payment recorded for {order.number}.")
        return redirect("admin:order-detail", object_id=order.public_id)
    return TemplateResponse(
        request,
        "retail_admin/order_detail_page.html",
        _detail_context(request, order, payment_form=form),
        status=409 if stale else 400,
    )


@require_POST
@transaction.atomic
def order_note(request, object_id):
    if not request.user.has_perm("checkout.change_order"):
        raise PermissionDenied
    order = get_object_or_404(Order, public_id=object_id)
    form = InternalNoteForm(request.POST)
    if form.is_valid():
        record(
            "internal_note",
            "checkout.order",
            order.pk,
            details={"note": form.cleaned_data["note"]},
            request=request,
        )
        messages.success(request, "Private order note added.")
        return redirect("admin:order-detail", object_id=order.public_id)
    return TemplateResponse(
        request,
        "retail_admin/order_detail_page.html",
        _detail_context(request, order, note_form=form),
        status=400,
    )


@require_GET
def orders_export(request):
    if not _can_view(request.user):
        raise PermissionDenied
    form, orders = _filtered_orders(request, request.GET.get("section", "all"))
    orders = _order_queue(
        orders, request.GET.get("section", "all"), form.cleaned_data.get("payment")
    )
    if not form.is_valid():
        messages.error(request, "Correct the order filters before exporting.")
        return redirect("admin:orders")

    def rows():
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Order ID",
                "Customer",
                "Date (PKT)",
                "Status",
                "Payment",
                "Method",
                "Fulfillment",
                "Total (PKR)",
                "Coupon",
                "Coupon discount (PKR)",
            ]
        )
        yield output.getvalue()
        for order in orders.iterator(chunk_size=500):
            output.seek(0)
            output.truncate(0)
            values = [
                order.number,
                f"{order.contact.get('first_name', '')} {order.contact.get('last_name', '')}",
                timezone.localtime(order.created_at, STORE_TIMEZONE).isoformat(),
                ORDER_STATUSES.get(order.status, order.status),
                order.payment_status,
                order.payment_method,
                order.delivery_method,
                str(order.total),
                order.coupon_snapshot.get("code", ""),
                str(order.coupon_discount),
            ]
            # Prefix formula-like user input so spreadsheet software treats it as text.
            writer.writerow(
                [
                    "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
                    for value in values
                ]
            )
            yield output.getvalue()

    response = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="retail-orders.csv"'
    return response


@require_GET
def order_receipt(request, object_id):
    if not _can_view(request.user):
        raise PermissionDenied
    order = get_object_or_404(Order.objects.prefetch_related("items"), public_id=object_id)
    return FileResponse(
        receipt_pdf(order),
        as_attachment=True,
        filename=f"{order.number}-receipt.pdf",
        content_type="application/pdf",
    )


@require_http_methods(["GET", "POST"])
@xframe_options_sameorigin
def order_label(request, object_id):
    if not _can_view(request.user):
        raise PermissionDenied
    can_change = request.user.has_perm("checkout.change_order")
    is_preview = request.method == "POST" and request.POST.get("action") == "preview"
    if request.method == "POST" and not can_change and not is_preview:
        raise PermissionDenied
    return_address_override = (
        DeliveryPolicy.objects.filter(pk=1).values_list("return_address", flat=True).first() or ""
    )
    default_return = return_address_override or StorefrontSettings.get_settings().store_address
    response_status = 200
    if is_preview:
        order = get_object_or_404(Order.objects.prefetch_related("items"), public_id=object_id)
        form = LabelForm(request.POST, order=order, default_return_address=default_return)
        if not form.is_valid():
            return JsonResponse(
                {"error": " ".join(" ".join(errors) for errors in form.errors.values())}, status=400
            )
        order.address = {**order.address, **form.corrected_address()}
        return TemplateResponse(
            request,
            "retail_admin/labels/preview.html",
            {
                "label": label_preview(order, form.shipping_data()),
            },
        )
    if request.method == "POST":
        with transaction.atomic():
            order = get_object_or_404(Order.objects.select_for_update(), public_id=object_id)
            form = LabelForm(request.POST, order=order, default_return_address=default_return)
            valid = form.is_valid()
            revision = order.shipping_updated_at.isoformat() if order.shipping_updated_at else ""
            if form.cleaned_data.get("expected_revision", "") != revision:
                form.add_error(
                    None, "Label details changed while this page was open. Reload before saving."
                )
                response_status = 409
            if request.POST.get("action") not in {"save", "download"}:
                form.add_error(None, "Choose Save changes or Save & download PDF.")
            if valid and not form.errors:
                shipping = form.shipping_data()
                corrected_address = {**order.address, **form.corrected_address()}
                address_changed = corrected_address != order.address
                if shipping != order.shipping_details or address_changed:
                    before = order.shipping_details
                    before_address = order.address
                    order.address = corrected_address
                    order.shipping_details = shipping
                    order.shipping_updated_at = timezone.now()
                    order.save(update_fields=["shipping_details", "shipping_updated_at", "address"])
                    record(
                        "shipping_details_change",
                        "checkout.order",
                        order.pk,
                        details={
                            "changes": {
                                key: {"from": before.get(key), "to": value}
                                for key, value in shipping.items()
                                if before.get(key) != value
                            },
                            **(
                                {
                                    "delivery_address": {
                                        "from": before_address,
                                        "to": corrected_address,
                                    }
                                }
                                if address_changed
                                else {}
                            ),
                        },
                        request=request,
                    )
                target = reverse("admin:order-label", args=[order.public_id])
                if request.POST["action"] == "download":
                    return redirect(target + "?download=1")
                messages.success(request, "Delivery label details saved.")
                return redirect(target)
            if response_status == 200:
                response_status = 400
    else:
        order = get_object_or_404(Order.objects.prefetch_related("items"), public_id=object_id)
        form = LabelForm(order=order, default_return_address=default_return)
        if request.GET.get("download") == "1" or request.GET.get("pdf") == "1":
            return FileResponse(
                label_pdf(order, form.initial),
                as_attachment=request.GET.get("download") == "1",
                filename=f"{order.number}-label.pdf",
                content_type="application/pdf",
            )
        if request.GET.get("preview") == "1":
            return TemplateResponse(
                request,
                "retail_admin/labels/preview.html",
                {
                    "label": label_preview(order, form.initial),
                },
            )
    preview = label_preview(order, form.initial)
    return TemplateResponse(
        request,
        "retail_admin/order_label.html",
        {
            **site.each_context(request),
            "title": "Delivery label studio",
            "order": order,
            "receipt": preview["receipt"],
            "label_form": form,
            "label": preview,
            "address_fields": [form[name] for name in ADDRESS_FIELDS],
            "can_change_label": can_change,
            "shipping_fields": [
                form[name]
                for name in (
                    "courier",
                    "service",
                    "tracking",
                    "hub_code",
                    "weight_kg",
                    "dimensions",
                    "pieces",
                    "instructions",
                    "return_address",
                )
            ],
            "layout_fields": [form[name] for name in ("contents", "show_skus", "show_prices")],
        },
        status=response_status,
    )


@require_http_methods(["GET", "POST"])
@transaction.atomic
def order_settings(request):
    can_change = request.user.has_perm("checkout.change_deliverypolicy")
    if not (can_change or request.user.has_perm("checkout.view_deliverypolicy")):
        raise PermissionDenied
    if request.method == "POST" and not can_change:
        raise PermissionDenied
    policy = DeliveryPolicy.objects.select_for_update().filter(pk=1).first()
    policy = policy if policy is not None else DeliveryPolicy(pk=1)
    revision = policy.updated_at.isoformat() if policy.updated_at else ""
    form = OrderSettingsForm(request.POST if request.method == "POST" else None, instance=policy)
    response_status = 200
    if request.method == "POST":
        before = {name: str(getattr(policy, name)) for name in OrderSettingsForm.Meta.fields}
        valid = form.is_valid()
        if form.cleaned_data.get("expected_revision", "") != revision:
            form.add_error(
                None, "Order settings changed while this page was open. Reload before saving."
            )
            response_status = 409
        if valid and not form.errors:
            if not policy._state.adding and not any(
                name in OrderSettingsForm.Meta.fields for name in form.changed_data
            ):
                messages.info(request, "Order settings are already up to date.")
                return redirect("admin:order-settings")
            try:
                with transaction.atomic():
                    saved = form.save()
                    record(
                        "order_settings_change",
                        "checkout.deliverypolicy",
                        saved.pk,
                        details={
                            "changes": {
                                name: {"from": before[name], "to": str(getattr(saved, name))}
                                for name in form.changed_data
                                if name in OrderSettingsForm.Meta.fields
                            }
                        },
                        request=request,
                    )
            except IntegrityError:
                form.add_error(
                    None,
                    "These settings were changed by another administrator. Reload before saving.",
                )
                response_status = 409
            else:
                messages.success(
                    request, "Order settings saved. New checkout quotes use these rules."
                )
                return redirect("admin:order-settings")
        elif response_status == 200:
            response_status = 400
    return TemplateResponse(
        request,
        "retail_admin/order_settings.html",
        {
            **site.each_context(request),
            "title": "Settings / Orders",
            "settings_form": form,
            "can_change_order_settings": can_change,
        },
        status=response_status,
    )
