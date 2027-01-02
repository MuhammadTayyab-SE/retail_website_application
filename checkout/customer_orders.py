from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import CharField, Count, Exists, OuterRef, Q, Value
from django.db.models.functions import Cast, Replace
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from access.audit import record
from access.customer_views import (
    CUSTOMER_LIST_PAGE_SIZE,
    account_form,
    account_page,
    customer_required,
)
from access.models import AuditEvent
from checkout.fulfilment import (
    COMPLETED_ORDER_STATUSES,
    FAILED_ORDER_STATUSES,
    ORDER_STATUSES,
    PRE_DISPATCH_CANCELLATION_STATUSES,
    fulfillment_steps,
)
from checkout.models import Order, OrderItem
from checkout.receipts import receipt_details
from checkout.services import CheckoutError, restore_cancelled_order_inventory
from notifications.services import order_cancelled_by_customer

CUSTOMER_ORDER_STATUS_FILTERS = {
    "in_progress": ("In progress", PRE_DISPATCH_CANCELLATION_STATUSES | FAILED_ORDER_STATUSES),
    "on_the_way": ("On the way", {"shipped"}),
    "completed": ("Completed", COMPLETED_ORDER_STATUSES),
    "cancelled": ("Cancelled", {"cancelled", "rejected"}),
    "returned": ("Returned", {"returned"}),
}


class OrderFilters(forms.Form):
    q = forms.CharField(
        label="Search orders",
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={"placeholder": "Order number, product or SKU"}),
    )
    status = forms.ChoiceField(
        required=False,
        choices=[
            ("", "All orders"),
            *((key, label) for key, (label, _) in CUSTOMER_ORDER_STATUS_FILTERS.items()),
        ],
    )
    start = forms.DateField(
        required=False,
        label="From date",
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    end = forms.DateField(
        required=False,
        label="To date",
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )

    def __init__(self, *args, repeat=False, **kwargs):
        super().__init__(*args, **kwargs)
        if repeat:
            self.fields["status"].choices = [
                ("", "All statuses"),
                *(
                    (key, label)
                    for key, label in ORDER_STATUSES.items()
                    if key in COMPLETED_ORDER_STATUSES
                ),
            ]

    def clean(self):
        values = super().clean()
        if values.get("start") and values.get("end") and values["start"] > values["end"]:
            self.add_error("end", "Choose an end date on or after the start date.")
        return values


class OrderCancellationForm(forms.Form):
    reason = forms.CharField(label="Reason for cancellation", max_length=500)


def order_status_label(order):
    return (
        "Distance review"
        if order.needs_distance_review
        else ORDER_STATUSES.get(order.status, order.status)
    )


def order_timeline(order):
    entries = [
        {"label": "Order placed", "time": order.created_at, "status": "placed"},
    ]
    events = (
        AuditEvent.objects.filter(
            module="checkout.order",
            target_id=str(order.pk),
            action__in=("status_change", "cash_collected"),
        )
        .order_by("-occurred_at", "-pk")
        .values_list("action", "occurred_at", "details__to", "details__from")[:50]
    )
    for action, occurred_at, status, previous_status in reversed(events):
        label = (
            "Cash payment recorded" if action == "cash_collected" else ORDER_STATUSES.get(status)
        )
        if label:
            entries.append(
                {
                    "label": label,
                    "time": occurred_at,
                    "status": status,
                    "previous_status": previous_status,
                }
            )
    return entries


STATUS_EXPLANATIONS = {
    "placed": "Your order has been received and is awaiting manual store confirmation.",
    "delivery_review": "We are reviewing the delivery distance for this order.",
    "confirmed": "Our store team has confirmed your order.",
    "processing": "Our team is preparing and packing your products.",
    "ready_for_dispatch": "Your order is ready to leave the store.",
    "ready_for_pickup": "Your order is ready to collect from the store.",
    "shipped": "Your order is out for delivery.",
    "delivered": "Your order has been delivered.",
    "collected": "Your order has been collected from the store.",
    "complete": "This order is complete.",
    "cancelled": "This order has been cancelled. Contact the store if you need help.",
    "rejected": "The store could not accept this order. Contact the store for assistance.",
    "failed": "The delivery could not be completed. Contact the store for the next steps.",
    "pickup_failed": "The order was not collected. Contact the store to arrange pickup.",
    "returned": "This order has been returned.",
}


def tracking_steps(order, timeline=None):
    if timeline is None:
        timeline = order_timeline(order)
    status_entries = {entry["status"]: entry for entry in timeline}
    return fulfillment_steps(
        order,
        {status: entry["time"] for status, entry in status_entries.items()},
        status_entries.get(order.status, {}).get("previous_status"),
    )


def customer_can_cancel(order):
    return order.payment_status == "unpaid" and order.status in PRE_DISPATCH_CANCELLATION_STATUSES


@account_page
@require_GET
@customer_required
def order_history(request, profile, *, repeat=False):
    orders = Order.objects.filter(user_id=profile.user_id)
    query = request.GET.copy()
    previous_status = query.get("status")
    if repeat:
        orders = orders.filter(status__in=COMPLETED_ORDER_STATUSES)
    elif previous_status in ORDER_STATUSES and previous_status not in CUSTOMER_ORDER_STATUS_FILTERS:
        # Old order-history links specified an individual status.
        for key, (_, statuses) in CUSTOMER_ORDER_STATUS_FILTERS.items():
            if previous_status in statuses:
                query["status"] = key
                break
    form = OrderFilters(query, repeat=repeat)
    filters_valid = form.is_valid()
    if filters_valid:
        data = form.cleaned_data
        if data["q"]:
            search = data["q"]
            reference = search.upper().removeprefix("SHR-").replace("-", "")
            items = OrderItem.objects.filter(order_id=OuterRef("pk")).filter(
                Q(name__icontains=search) | Q(sku__icontains=search)
            )
            matching = Q(Exists(items))
            if reference:
                orders = orders.alias(
                    reference=Replace(Cast("public_id", CharField()), Value("-"), Value(""))
                )
                matching |= Q(reference__istartswith=reference)
            orders = orders.filter(matching)
        if data["status"]:
            if repeat:
                orders = orders.filter(status=data["status"])
            else:
                _, statuses = CUSTOMER_ORDER_STATUS_FILTERS[data["status"]]
                orders = orders.filter(status__in=statuses)
        if data["start"]:
            orders = orders.filter(created_at__date__gte=data["start"])
        if data["end"]:
            orders = orders.filter(created_at__date__lte=data["end"])
    else:
        orders = orders.none()
    summary = orders.annotate(item_count=Count("items")).order_by("-created_at", "-pk")
    page = Paginator(summary, CUSTOMER_LIST_PAGE_SIZE).get_page(request.GET.get("page"))
    for order in page:
        order.customer_status = order_status_label(order)
    for key in list(query):
        if key not in form.fields or not query[key].strip():
            query.pop(key)
    return render(
        request,
        "catalog/storefront/account_orders.html",
        {
            "page_title": "Buy Again" if repeat else "My Orders",
            "order_list_route": "customer:buy-again-history" if repeat else "customer:orders",
            "repeat": repeat,
            "account_navigation": True,
            "filters": form,
            "filters_valid": filters_valid,
            "orders": page,
            "query": query.urlencode(),
        },
    )


@account_page
@require_GET
@customer_required
def order_detail(request, profile, public_id):
    order = get_object_or_404(
        Order.objects.prefetch_related("items"), public_id=public_id, user_id=profile.user_id
    )
    timeline = order_timeline(order)
    return render(
        request,
        "catalog/storefront/account_order_detail.html",
        {
            "page_title": order.number,
            "account_navigation": True,
            "order": order,
            "receipt": receipt_details(order),
            "account_order": True,
            "timeline": timeline,
            "order_progress": tracking_steps(order, timeline),
            "may_cancel": customer_can_cancel(order),
        },
    )


@account_page
@require_http_methods(["GET", "POST"])
@customer_required
def order_cancel(request, profile, public_id):
    orders = Order.objects.filter(user_id=profile.user_id)
    title = "Cancel order"
    form = OrderCancellationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                order = get_object_or_404(orders.select_for_update(), public_id=public_id)
                if not customer_can_cancel(order):
                    raise CheckoutError("This order can no longer be cancelled online.")
                previous_status = order.status
                restore_cancelled_order_inventory(order, actor=request.user)
                order.status = "cancelled"
                order.save(update_fields=("status",))
                record(
                    "status_change",
                    "checkout.order",
                    order.pk,
                    details={
                        "from": previous_status,
                        "to": order.status,
                        "reason": form.cleaned_data["reason"],
                        "cancellation_confirmed": True,
                        "inventory_restored": True,
                    },
                )
                order_cancelled_by_customer(order)
            messages.success(request, "Your order was cancelled.")
            return redirect("customer:order-detail", public_id=public_id)
        except CheckoutError as problem:
            form.add_error(None, str(problem))
    order = get_object_or_404(orders, public_id=public_id)
    if not customer_can_cancel(order):
        return account_form(
            request,
            title,
            notice="This order can no longer be cancelled online.",
            account_navigation=True,
        )
    return account_form(
        request,
        title,
        "Confirm cancellation",
        form,
        notice=f"Cancel order {order.number}?",
        account_navigation=True,
    )
