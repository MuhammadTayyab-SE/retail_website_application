"""Filter and summary data shared by the admin list pages."""

from urllib.parse import urlencode

from django.db.models import Count, Q


def drop_blank_filters(request):
    """Browsers submit unused selects as blanks, which Django would match exactly."""
    params = request.GET.copy()
    for name in list(params):
        if not params[name]:
            del params[name]
    request.GET = params


def list_filter(request, name, label, empty_label, options):
    return {
        "name": name,
        "label": label,
        "empty_label": empty_label,
        "options": options,
        "selected": request.GET.get(name, ""),
    }


def status_filter(request):
    return list_filter(
        request,
        "is_active__exact",
        "Status",
        "All statuses",
        [("1", "Active"), ("0", "Inactive")],
    )


def stat_card(request, label, value, icon, params=None):
    """A summary figure. Pass params, even empty, to link it to the rows it counts."""
    card = {"label": label, "value": value, "icon": icon}
    if params is not None:
        ignored = {"o", "p", "all", "e"}
        current = {name: item for name, item in request.GET.items() if name not in ignored}
        card["url"] = f"{request.path}?{urlencode(params)}" if params else request.path
        card["selected"] = current == params
    return card


def status_stats(request, counts, total_label="Total"):
    return [
        stat_card(request, total_label, counts["total"], "total", {}),
        stat_card(request, "Active", counts["active"], "active", {"is_active__exact": "1"}),
        stat_card(request, "Inactive", counts["inactive"], "inactive", {"is_active__exact": "0"}),
    ]


def status_counts(queryset):
    return queryset.aggregate(
        total=Count("pk"),
        active=Count("pk", filter=Q(is_active=True)),
        inactive=Count("pk", filter=Q(is_active=False)),
    )
