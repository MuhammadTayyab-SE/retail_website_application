ORDER_STATUSES = {
    "confirmed": "Order Confirmed",
    "ready_for_dispatch": "Ready for Dispatch",
    "rejected": "Rejected",
    "placed": "Order Placed",
    "delivery_review": "Distance review",
    "processing": "Preparing Order",
    "shipped": "Out for Delivery",
    "ready_for_pickup": "Ready for pickup",
    "delivered": "Delivered",
    "returned": "Returned",
    "collected": "Picked Up",
    "complete": "Complete",
    "cancelled": "Cancelled",
    "failed": "Delivery failed",
}

STATUS_PATHS = {
    "delivery": ["placed", "confirmed", "processing", "ready_for_dispatch", "shipped", "delivered"],
    "pickup": ["placed", "confirmed", "processing", "ready_for_pickup", "collected"],
}

PRE_DISPATCH_CANCELLATION_STATUSES = frozenset(
    {
        "placed",
        "delivery_review",
        "confirmed",
        "processing",
        "ready_for_dispatch",
        "ready_for_pickup",
    }
)


COMPLETED_ORDER_STATUSES = frozenset({"delivered", "collected", "complete"})
ACTIVE_ORDER_STATUSES = PRE_DISPATCH_CANCELLATION_STATUSES | {"shipped"}
