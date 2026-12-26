from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from access.audit import record
from access.customer_views import account_form, account_page, customer_required
from access.models import AuditEvent
from checkout.fulfilment import ORDER_STATUSES, PRE_DISPATCH_CANCELLATION_STATUSES
from checkout.models import Order
from checkout.receipts import receipt_details
from checkout.services import CheckoutError, restore_cancelled_order_inventory


class OrderFilters(forms.Form):
    status = forms.ChoiceField(
        required=False, choices=[("", "All statuses"), *ORDER_STATUSES.items()]
    )
    start = forms.DateField(
        required=False, label="From", widget=forms.DateInput(attrs={"type": "date"})
    )
    end = forms.DateField(
        required=False, label="To", widget=forms.DateInput(attrs={"type": "date"})
    )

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
        {"label": "Order placed", "time": order.created_at},
    ]
    events = (
        AuditEvent.objects.filter(
            module="checkout.order",
            target_id=str(order.pk),
            action__in=("status_change", "cash_collected"),
        )
        .order_by("-occurred_at", "-pk")
        .values_list("action", "occurred_at", "details__to")[:50]
    )
    for action, occurred_at, status in reversed(events):
        label = (
            "Cash payment recorded" if action == "cash_collected" else ORDER_STATUSES.get(status)
        )
        if label:
            entries.append({"label": label, "time": occurred_at})
    return entries


def customer_can_cancel(order):
    return order.payment_status == "unpaid" and order.status in PRE_DISPATCH_CANCELLATION_STATUSES


@account_page
@require_GET
@customer_required
def order_history(request, profile):
    orders = Order.objects.filter(user_id=profile.user_id)
    form = OrderFilters(request.GET)
    if form.is_valid():
        data = form.cleaned_data
        if data["status"]:
            orders = orders.filter(status=data["status"])
        if data["start"]:
            orders = orders.filter(created_at__date__gte=data["start"])
        if data["end"]:
            orders = orders.filter(created_at__date__lte=data["end"])
    summary = orders.annotate(item_count=Count("items")).order_by("-created_at", "-pk")
    page = Paginator(summary, 12).get_page(request.GET.get("page"))
    for order in page:
        order.customer_status = order_status_label(order)
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "catalog/storefront/account_orders.html",
        {
            "page_title": "My orders",
            "account_navigation": True,
            "filters": form,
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
    return render(
        request,
        "catalog/checkout/confirmation.html",
        {
            "order": order,
            "receipt": receipt_details(order),
            "account_order": True,
            "timeline": order_timeline(order),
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
