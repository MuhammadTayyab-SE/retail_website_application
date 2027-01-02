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
# Orders that ended without a sale, so their totals never count as order value.
NOT_SOLD_STATUSES = frozenset({"cancelled", "rejected", "returned"})
FAILED_ORDER_STATUSES = frozenset({"failed", "pickup_failed"})
ACTIVE_ORDER_STATUSES = PRE_DISPATCH_CANCELLATION_STATUSES | FAILED_ORDER_STATUSES | {"shipped"}


def fulfillment_steps(order, recorded_times, previous_status=None):
    path = STATUS_PATHS.get(order.delivery_method, STATUS_PATHS["delivery"])
    status = order.status
    is_return = status == "returned" and order.delivery_method == "delivery"
    is_exception = status in FAILED_ORDER_STATUSES | {"cancelled", "rejected"}
    if is_return:
        path = [*path[:-1], "returned"]
    elif is_exception:
        last_reached = {
            "failed": "shipped",
            "pickup_failed": "ready_for_pickup",
            "delivery_review": "placed",
        }
        milestone = last_reached.get(previous_status, previous_status)
        if milestone not in path:
            milestone = last_reached.get(status)
        if milestone not in path:
            milestone = next((step for step in reversed(path) if step in recorded_times), "placed")
        path = [*path[: path.index(milestone) + 1], status]

    stopped = status not in path and status not in {"delivery_review", "complete"}
    finished = is_return or is_exception or status in COMPLETED_ORDER_STATUSES
    current = {
        "placed": "confirmed",
        "delivery_review": "confirmed",
        "confirmed": "processing",
    }.get(status, status)
    if stopped or finished:
        current = None

    steps = []
    for step in path:
        time = order.created_at if step == "placed" else recorded_times.get(step)
        if is_exception and step == status:
            state = "exception"
        elif step == current:
            state = "current"
        elif finished or step == "placed" or step in recorded_times or step == status:
            state = "completed"
        elif stopped:
            state = "not_reached"
        else:
            state = "pending"
        steps.append({"status": step, "label": ORDER_STATUSES[step], "time": time, "state": state})
    return steps
