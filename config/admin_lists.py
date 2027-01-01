"""Filter data shared by the admin list pages."""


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
