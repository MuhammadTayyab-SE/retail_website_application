"""Group a role's permissions by the part of the admin they open.

Only the presentation lives here. RoleForm decides which permissions can be granted.
"""

ACTIONS = {"view": "View", "add": "Add", "change": "Edit", "delete": "Delete"}

GROUPS = [
    (
        "Catalog",
        {
            "product": "Products",
            "category": "Categories",
            "parentcategory": "Parent categories",
            "brand": "Brands",
        },
    ),
    (
        "Inventory",
        {"inventorybalance": "Stock levels", "stockmovement": "Stock movements"},
    ),
    ("Orders", {"order": "Orders", "deliverypolicy": "Order settings"}),
    (
        "Marketing",
        {
            "banner": "Banners",
            "homepagenews": "Announcements",
            "homepagenewssettings": "Announcement settings",
            "dealsettings": "Deal of the Week",
            "deal": "Bundle deals",
            "dealitem": "Bundle deal products",
            "dealphoto": "Bundle deal photos",
            "coupon": "Coupons",
            "campaign": "Campaigns",
        },
    ),
    (
        "Storefront & pricing",
        {
            "storefrontsettings": "Storefront details & policies",
            "weightdiscounttier": "Weight discounts",
            "weightpurchaserule": "Weight purchase rules",
        },
    ),
    (
        "Customers",
        {"customerprofile": "Customer list", "customerauthsettings": "Customer sign-in"},
    ),
]


def permission_groups(permissions):
    """Return [(group, [(module, {action: item}, [(label, item)])])] for (permission, item) pairs.

    A permission without a place above still appears, under Other, so none can be hidden.
    """
    modules = {}
    for permission, item in permissions:
        action, _, subject = permission.codename.partition("_")
        if action not in ACTIONS:
            subject = permission.content_type.model
        actions, extras = modules.setdefault(subject, ({}, []))
        if action in ACTIONS:
            actions[action] = item
        else:
            label = permission.name.removeprefix("Can ")
            extras.append((label[:1].upper() + label[1:], item))
    result = []
    for title, names in GROUPS:
        rows = [(name, *modules.pop(key)) for key, name in names.items() if key in modules]
        if rows:
            result.append((title, rows))
    if modules:
        rows = [(key.replace("_", " ").capitalize(), *found) for key, found in modules.items()]
        result.append(("Other", rows))
    return result


def permission_summary(permissions):
    """Return [(group, [module names])], marking the modules that can only be viewed."""
    return [
        (
            title,
            [
                f"{name} (view only)" if set(actions) == {"view"} and not extras else name
                for name, actions, extras in rows
            ],
        )
        for title, rows in permission_groups((item, item) for item in permissions)
    ]
