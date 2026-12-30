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
    "pickup_failed": "Pickup failed",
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
FAILED_ORDER_STATUSES = frozenset({"failed", "pickup_failed"})
ACTIVE_ORDER_STATUSES = PRE_DISPATCH_CANCELLATION_STATUSES | FAILED_ORDER_STATUSES | {"shipped"}


def fulfillment_steps(order, recorded_times):
    path = STATUS_PATHS.get(order.delivery_method, STATUS_PATHS["delivery"])
    status = order.status
    if status == "returned" and order.delivery_method == "delivery":
        path = [*path[:-1], "returned"]
    stopped = status not in path and status not in {"delivery_review", "complete"}
    reached = path[-1] if status == "complete" else status
    current = {
        "placed": "confirmed",
        "delivery_review": "confirmed",
        "confirmed": "processing",
    }.get(status, status)
    if stopped or status in COMPLETED_ORDER_STATUSES or status == "returned":
        current = None

    steps = []
    for step in path:
        time = order.created_at if step == "placed" else recorded_times.get(step)
        if step == current:
            state = "current"
        elif step == "placed" or step in recorded_times or step == reached:
            state = "completed"
        elif stopped or status == "returned":
            state = "not_reached"
        else:
            state = "pending"
        steps.append({"status": step, "label": ORDER_STATUSES[step], "time": time, "state": state})
    return steps
