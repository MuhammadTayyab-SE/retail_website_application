"""The Retail Admin menu and the Settings page, grouped by category.

Entries only appear when the signed-in user may open the page behind them. The pages check
permissions again themselves.
"""

from django.urls import reverse

ICONS = {
    "dashboard": "M4 3h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm11 0h5a1 "
    "1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM4 14h5a1 1 0 0 1 1 1v5a1 1 0 0 "
    "1-1 1H4a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1Zm11 0h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 "
    "1-1-1v-5a1 1 0 0 1 1-1Z",
    "layers": "m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5",
    "box": "m12 3 8 4v10l-8 4-8-4V7l8-4Zm-8 4 8 4 8-4m-8 4v10",
    "bag": "M6 7h12l2 14H4L6 7Zm3 1V6a3 3 0 0 1 6 0v2",
    "announce": "M4 10v4h3l9 5V5l-9 5H4Zm3 4 1 6h3l-1-4.5M19 9.5a4 4 0 0 1 0 5",
    "users": "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-7 10v-2a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v2M16 "
    "3.5a4 4 0 0 1 0 7M18 14.5a5 5 0 0 1 4 4.5v2",
    "chart": "M4 20V4m0 16h16M8 16v-4m4 4V8m4 8v-6",
    "shield": "m12 3 8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3Zm-3.5 9 2.5 2.5 4.5-5",
    "truck": "M3 6h11v11H3V6Zm11 4h4l3 3v4h-7v-7ZM7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Zm10 0a2 2 0 1 0 "
    "0-4 2 2 0 0 0 0 4Z",
    "card": "M3 5h18v14H3V5Zm0 5h18M7 15h4",
    "store": "M4 10v10h16V10M3 9l2-5h14l2 5a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0Zm6 11v-6h6v6",
    "photo": "M3 5h18v14H3V5Zm0 11 5-5 4 4 3-3 6 5M16 9h.01",
    "gift": "M20 12v8H4v-8m16-4H4v4h16V8Zm-8 12V8m0 0H8.5A2.5 2.5 0 1 1 12 4.5V8Zm0 "
    "0h3.5A2.5 2.5 0 1 0 12 4.5V8Z",
    "ticket": "M3 7h18v4a2 2 0 0 0 0 4v3H3v-3a2 2 0 0 0 0-4V7Zm11 0v11",
    "bell": "M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4",
    "lock": "M5 11h14v10H5V11Zm3 0V7a4 4 0 1 1 8 0v4m-4 4v2",
}

CATALOG_APPS = {"catalog", "checkout"}


def route_name(request):
    return (request.resolver_match.url_name or "") if request.resolver_match else ""


def registered_models(context):
    """Models this user may open, by class name."""
    return {
        model["object_name"]: {**model, "app_label": app["app_label"]}
        for app in context.get("available_apps") or []
        for model in app["models"]
        if model.get("admin_url")
    }


def admin_menu(context):
    """Return the menu sections, and how the Settings link below them is marked."""
    allowed = context.get
    route = route_name(context["request"])
    models = registered_models(context)

    def page(title, url_name, *args, show=True, active=None):
        active = route == url_name.removeprefix("admin:") if active is None else active
        return show and {"title": title, "url": reverse(url_name, args=args), "active": active}

    def listing(object_name, title=None, active=True):
        model = models.pop(object_name, None)
        return model and {
            "title": title or model["name"],
            "url": model["admin_url"],
            "active": active and route.startswith(f"{model['app_label']}_{object_name.lower()}_"),
        }

    on_parent = bool(
        allowed("is_parent_list")
        or allowed("adding_parent")
        or getattr(allowed("original"), "is_parent_category", False)
    )

    def order_route(key):
        return ("admin:orders",) if key == "all" else ("admin:order-workspace", key)

    order_pages = {
        entry["key"]: page(
            entry["title"],
            *order_route(entry["key"]),
            show=allowed("can_view_orders"),
            active=entry["active"],
        )
        for entry in allowed("order_navigation") or []
    }
    order_reports = order_pages.pop("reports", None)

    dashboard = [page("Dashboard", "admin:index")]
    catalog = [
        page(
            "Parent Categories",
            "admin:catalog_parent_categories",
            show=allowed("can_view_parents"),
            active=on_parent,
        ),
        listing("Category", active=not on_parent),
        listing("Brand"),
        listing("Product", active=not allowed("is_inventory_workspace")),
    ]
    inventory = [
        page(entry["title"], entry["route"], show=entry["visible"], active=entry["active"])
        for entry in allowed("stock_navigation") or []
    ]
    marketing = [
        listing("Banner"),
        listing("HomepageNews"),
        page("Deal of the Week", "admin:deal-settings", show=allowed("can_view_deal_settings")),
        listing("Deal", "Bundle deals"),
        listing("Coupon", active=route != "checkout_coupon_performance"),
        listing("Campaign"),
    ]
    customers = [listing("CustomerProfile", "Customer list")]
    reports = [
        order_reports,
        page(
            "Coupon performance",
            "admin:checkout_coupon_performance",
            show=allowed("can_view_coupons") and allowed("can_view_orders"),
        ),
    ]
    team = [listing("User"), listing("Role"), listing("AuditEvent")]
    # A model registered later still gets a link, even before it is given a category here.
    for name, model in list(models.items()):
        (catalog if model["app_label"] in CATALOG_APPS else team).append(listing(name))
    catalog.append(page("View catalog", "catalog-view", show=allowed("can_view_products")))
    team.append(
        page(
            "Account & security",
            "admin:password_change",
            show=context["request"].user.has_usable_password(),
            active=route in {"password_change", "password_change_done"},
        )
    )

    sections = [
        (
            "Workspace",
            [
                ("dashboard", "Dashboard", "dashboard", dashboard),
                ("catalog", "Catalog", "layers", catalog),
                ("inventory", "Inventory", "box", inventory),
                ("orders", "Orders", "bag", list(order_pages.values())),
                ("marketing", "Marketing", "announce", marketing),
            ],
        ),
        (
            "Management",
            [
                ("customers", "Customers", "users", customers),
                ("reports", "Reports", "chart", reports),
                ("team", "Team & security", "shield", team),
            ],
        ),
    ]
    menu = []
    for label, groups in sections:
        shown = []
        for key, title, icon, pages in groups:
            pages = [item for item in pages if item]
            if pages:
                shown.append(
                    {
                        "key": key,
                        "title": title,
                        "icon": ICONS[icon],
                        "pages": pages,
                        "active": any(item["active"] for item in pages),
                    }
                )
        if shown:
            menu.append({"label": label, "groups": shown})

    in_menu = any(group["active"] for section in menu for group in section["groups"])
    settings_current = ""
    if route == "settings":
        settings_current = "page"
    elif allowed("is_settings_workspace") and not in_menu:
        settings_current = "location"
    return {"sections": menu, "settings_current": settings_current}


def settings_panels(context, query=""):
    """Return the Settings page panels, limited to settings that match every searched word."""
    allowed = context.get
    user = context["request"].user
    order_settings = allowed("can_view_order_settings")
    customer_sign_in = user.has_perm("access.view_customerauthsettings") or user.has_perm(
        "access.change_customerauthsettings"
    )
    own_password = user.has_usable_password()
    order_settings_url = reverse("admin:order-settings")
    # Each panel has a title, a colour and its settings. Each setting has: shown, title,
    # description, icon, address, extra search words.
    panels = [
        (
            "Store operations",
            "green",
            [
                (
                    order_settings,
                    "Order settings",
                    "Set checkout rules, order limits, tax and dispatch details.",
                    "bag",
                    order_settings_url,
                    "minimum order confirmation workflow label return address distance radius",
                ),
                (
                    order_settings,
                    "Delivery & pickup",
                    "Turn delivery and pickup on or off and set pickup fees.",
                    "truck",
                    f"{order_settings_url}#order-settings-fulfillment-title",
                    "shipping fulfillment charges",
                ),
                (
                    order_settings,
                    "Payment methods",
                    "Choose how customers can pay.",
                    "card",
                    f"{order_settings_url}#order-settings-checkout-title",
                    "cash on delivery COD bank transfer account",
                ),
            ],
        ),
        (
            "Storefront",
            "blue",
            [
                (
                    allowed("can_view_storefront_settings"),
                    "Storefront details & policies",
                    "Edit contact details, social links and store policies.",
                    "store",
                    reverse("admin:catalog_storefrontsettings_change", args=[1]),
                    "phone email address map privacy terms returns",
                ),
                (
                    allowed("can_view_banners"),
                    "Banners",
                    "Manage homepage images and where they appear.",
                    "photo",
                    reverse("admin:catalog_banner_changelist"),
                    "marketing promotion placement",
                ),
                (
                    allowed("can_view_homepage_news"),
                    "Announcements",
                    "Update the messages shown to customers.",
                    "announce",
                    reverse("admin:catalog_homepagenews_changelist"),
                    "marketing news",
                ),
            ],
        ),
        (
            "Promotions",
            "amber",
            [
                (
                    allowed("can_view_deal_settings"),
                    "Deal of the Week",
                    "Choose the featured deal, its homepage title and banner.",
                    "gift",
                    reverse("admin:deal-settings"),
                    "marketing weekly",
                ),
                (
                    allowed("can_view_deals"),
                    "Bundle deals",
                    "Manage bundle products, prices and availability.",
                    "box",
                    reverse("admin:catalog_deal_changelist"),
                    "marketing offers",
                ),
                (
                    allowed("can_view_coupons"),
                    "Coupons",
                    "Create discount codes and set their value.",
                    "ticket",
                    reverse("admin:checkout_coupon_changelist"),
                    "marketing percentage",
                ),
                (
                    allowed("can_view_campaigns"),
                    "Campaigns",
                    "Tell customers about an offer with a pop-up, notification or email.",
                    "announce",
                    reverse("admin:notifications_campaign_changelist"),
                    "marketing popup push newsletter countdown",
                ),
            ],
        ),
        (
            "Accounts & access",
            "purple",
            [
                (
                    True,
                    "Account & security",
                    "Change the password for your admin account."
                    if own_password
                    else "Your sign-in provider manages your password.",
                    "shield",
                    reverse("admin:password_change") if own_password else "",
                    "sign-in",
                ),
                (
                    True,
                    "Notifications",
                    "Choose your alerts and turn them on for this device.",
                    "bell",
                    reverse("admin:notifications"),
                    "browser push alerts orders stock",
                ),
                (
                    customer_sign_in,
                    "Customer authentication",
                    "Manage customer registration, Google sign-in and email delivery.",
                    "lock",
                    reverse("admin:access_customerauthsettings_change", args=[1]),
                    "sign-up verification phone country",
                ),
                (
                    user.is_superuser,
                    "Team & permissions",
                    "Manage staff, their roles and access.",
                    "users",
                    reverse("admin:auth_user_changelist"),
                    "workers employees",
                ),
            ],
        ),
    ]

    words = query.casefold().split()
    result = []
    for title, colour, settings in panels:
        rows = []
        for shown, name, description, icon, url, keywords in settings:
            text = f"{title} {name} {description} {keywords}".casefold()
            if not shown or not all(word in text for word in words):
                continue
            rows.append(
                {"title": name, "description": description, "icon": ICONS[icon], "url": url}
            )
        if rows:
            result.append({"title": title, "colour": colour, "settings": rows})
    return result
