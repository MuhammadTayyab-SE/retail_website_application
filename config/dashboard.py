from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, DateField, Exists, F, OuterRef, Q, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.utils import timezone

from catalog.models import Product, ProductVariant
from checkout.fulfilment import NOT_SOLD_STATUSES
from checkout.models import Order, OrderItem

STORE_TIMEZONE = ZoneInfo("Asia/Karachi")
PAID = Q(payment_status="paid")
WEIGHT = Q(inventory_unit=ProductVariant.Unit.KG)
PIECES = Q(inventory_unit__in=["", ProductVariant.Unit.EACH])


def _period_change(current, previous):
    if not previous:
        return 100 if current else 0
    return float(round((current - previous) * 100 / previous, 1))


def _sales_summary(start, end, monthly):
    start_at = datetime.combine(start, time.min, STORE_TIMEZONE)
    end_at = datetime.combine(end, time.min, STORE_TIMEZONE)
    previous_start = start_at - timedelta(days=(end - start).days)
    orders = Order.objects.exclude(status__in=NOT_SOLD_STATUSES)
    current = orders.filter(created_at__gte=start_at, created_at__lt=end_at)
    previous = orders.filter(created_at__gte=previous_start, created_at__lt=start_at).aggregate(
        orders=Count("pk"),
        paid=Count("pk", filter=PAID),
        revenue=Sum("total", filter=PAID, default=0),
    )
    items = OrderItem.objects.filter(
        order__created_at__gte=start_at, order__created_at__lt=end_at
    ).exclude(order__status__in=NOT_SOLD_STATUSES)
    if monthly:
        order_date = TruncMonth("created_at", tzinfo=STORE_TIMEZONE, output_field=DateField())
        buckets = [
            start.replace(month=month) for month in range(1, (end - timedelta(days=1)).month + 1)
        ]
    else:
        order_date = TruncDate("created_at", tzinfo=STORE_TIMEZONE)
        buckets = [start + timedelta(days=day) for day in range((end - start).days)]

    sales = {
        row["bucket"]: row
        for row in current.order_by()
        .values(bucket=order_date)
        .annotate(
            orders=Count("pk"), paid=Count("pk", filter=PAID), revenue=Sum("total", filter=PAID)
        )
    }
    revenue = sum(row["revenue"] or 0 for row in sales.values())
    order_count = sum(row["orders"] for row in sales.values())
    paid = sum(row["paid"] for row in sales.values())
    aov = revenue / paid if paid else 0
    previous_aov = previous["revenue"] / previous["paid"] if previous["paid"] else 0
    chart = [
        {
            "label": bucket.strftime("%b" if monthly else "%d %b"),
            "revenue": float(sales.get(bucket, {}).get("revenue") or 0),
            "orders": sales.get(bucket, {}).get("orders", 0),
        }
        for bucket in buckets
    ]
    return {
        "revenue": float(revenue),
        "orders": order_count,
        "aov": float(aov),
        "revenue_change": _period_change(revenue, previous["revenue"]),
        "orders_change": _period_change(order_count, previous["orders"]),
        "aov_change": _period_change(aov, previous_aov),
        "chart": chart,
    }, items


def _inventory_summary():
    variants = ProductVariant.objects.filter(product_id=OuterRef("pk"), is_active=True)
    in_stock = variants.filter(inventory_balance__on_hand__gt=F("inventory_balance__reserved"))
    healthy_stock = in_stock.filter(
        inventory_balance__on_hand__gt=(
            F("inventory_balance__reserved") + F("inventory_balance__low_stock_threshold")
        )
    )
    return Product.objects.alias(
        has_sale_variant=Exists(variants.filter(is_on_sale=True)),
        in_stock=Exists(in_stock),
        healthy_stock=Exists(healthy_stock),
    ).aggregate(
        total=Count("pk"),
        active=Count("pk", filter=Q(is_active=True)),
        inactive=Count("pk", filter=Q(is_active=False)),
        on_sale=Count("pk", filter=Q(has_sale_variant=True)),
        out_of_stock=Count("pk", filter=Q(is_active=True, in_stock=False)),
        low_stock=Count("pk", filter=Q(is_active=True, in_stock=True, healthy_stock=False)),
    )


def attention_count(user):
    can_view_orders = any(
        user.has_perm(f"checkout.{action}_order") for action in ("view", "change")
    )
    can_view_products = any(
        user.has_perm(f"catalog.{action}_product") for action in ("view", "change")
    )
    count = Order.objects.filter(status="placed").count() if can_view_orders else 0
    if can_view_products:
        inventory = _inventory_summary()
        count += inventory["out_of_stock"] + inventory["low_stock"]
    return count


def dashboard_payload(user, period=None):
    days = {"1": 1, "3": 3, "7": 7, "30": 30, "90": 90, "365": 365}.get(str(period), 1)
    today = timezone.localdate(timezone=STORE_TIMEZONE)
    start = today.replace(month=1, day=1) if days == 365 else today - timedelta(days=days - 1)
    can_view_orders = any(
        user.has_perm(f"checkout.{action}_order") for action in ("view", "change")
    )
    can_view_products = any(
        user.has_perm(f"catalog.{action}_product") for action in ("view", "change")
    )
    can_view_stock = any(
        user.has_perm(f"catalog.{permission}")
        for permission in ("view_inventorybalance", "adjust_variant_stock")
    )
    payload = {
        "period": days,
        "can_view_orders": can_view_orders,
        "can_view_products": can_view_products,
        "can_view_stock": can_view_stock,
        "revenue": 0,
        "orders": 0,
        "aov": 0,
        "pending": 0,
        "revenue_change": 0,
        "orders_change": 0,
        "aov_change": 0,
        "order_overview": {},
        "inventory": {},
        "top_products": [],
        "chart": [],
    }
    if can_view_orders:
        sales, items = _sales_summary(start, today + timedelta(days=1), days == 365)
        overview = Order.objects.aggregate(
            pending=Count("pk", filter=Q(status="placed")),
            processing=Count("pk", filter=Q(status="processing")),
            ready=Count("pk", filter=Q(status="ready_for_pickup")),
            shipped=Count("pk", filter=Q(status="shipped")),
            delivered=Count("pk", filter=Q(status__in=["delivered", "collected", "complete"])),
            cancelled=Count("pk", filter=Q(status="cancelled")),
            with_coupon=Count("pk", filter=~Q(coupon_snapshot={})),
        )
        payload.update(sales, order_overview=overview, pending=overview["pending"])
        if can_view_products:
            top_products = list(
                items.filter(PIECES | WEIGHT)
                .values(
                    "product_id",
                    product_name=Coalesce("product__name", "name"),
                    category=F("product__category__name"),
                )
                .annotate(
                    units=Sum("quantity", filter=PIECES, default=0),
                    weight_kg=Sum("quantity", filter=WEIGHT, default=0),
                    revenue=Sum("line_total", default=0),
                    piece_revenue=Sum("line_total", filter=PIECES, default=0),
                    weight_revenue=Sum("line_total", filter=WEIGHT, default=0),
                    piece_variants=Count("variant_id", filter=PIECES),
                    weight_variants=Count("variant_id", filter=WEIGHT),
                )
                .order_by("-revenue", "product_name", "product_id")[:5]
            )
            for row in top_products:
                row.pop("product_id")
                row["name"] = row.pop("product_name")
                row["category"] = row["category"] or ""
                row["units"] = int(row["units"])
                row["weight_kg"] = float(row["weight_kg"])
                row["quantities"] = [
                    {
                        "unit": unit,
                        "quantity": row[field],
                        "revenue": float(row.pop(f"{kind}_revenue")),
                        "historical": not row.pop(f"{kind}_variants"),
                    }
                    for unit, field, kind in [
                        ("each", "units", "piece"),
                        ("kg", "weight_kg", "weight"),
                    ]
                ]
                row["quantities"] = [entry for entry in row["quantities"] if entry["quantity"]]
                row["revenue"] = float(row["revenue"])
            payload["top_products"] = top_products

    if can_view_products:
        payload["inventory"] = _inventory_summary()
    return payload
