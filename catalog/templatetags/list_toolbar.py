from urllib.parse import urlencode

from django import template

register = template.Library()

PAGE_PARAMETERS = {"p", "page", "all", "e"}


def kept_parameters(request, filters):
    """Query values the toolbar has no control for, such as the sort order."""
    controlled = {"q", *PAGE_PARAMETERS, *(item["name"] for item in filters)}
    return [
        (name, value)
        for name, values in request.GET.lists()
        if name not in controlled
        for value in values
        if value
    ]


def list_url(request, parameters):
    return f"{request.path}?{urlencode(parameters)}" if parameters else request.path


@register.inclusion_tag("retail_admin/list_search.html", takes_context=True)
def list_search(context, label, placeholder, query="", filters=(), title="", count=0):
    return {
        "title": title,
        "count": count,
        "label": label,
        "placeholder": placeholder,
        "query": query,
        "has_filters": bool(filters),
        "active_count": sum(bool(item["selected"]) and item["name"] != "o" for item in filters),
        "kept": kept_parameters(context["request"], filters),
    }


@register.inclusion_tag("retail_admin/list_filters.html", takes_context=True)
def list_filters(context, filters=(), query="", shown=None, total=None):
    request = context["request"]
    kept = kept_parameters(request, filters)
    values = [(item["name"], item["selected"]) for item in filters if item["selected"]]
    if query:
        values.append(("q", query))
    labels = {"q": f"Search: {query}"}
    for item in filters:
        selected = str(item["selected"])
        options = {str(value): label for value, label in item.get("options", ())}
        labels[item["name"]] = f"{item['label']}: {options.get(selected, selected)}"
    chips = []
    for name, _ in values:
        others = kept + [pair for pair in values if pair[0] != name]
        chips.append({"label": labels[name], "url": list_url(request, others)})
    popup = [(name, value) for name, value in kept if name in {"_popup", "_to_field"}]
    return {
        "filters": filters,
        "chips": chips,
        "clear_url": list_url(request, popup),
        "shown": shown,
        "total": total,
        "narrowed": bool(chips) or shown != total,
    }
