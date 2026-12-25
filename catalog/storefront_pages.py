POLICY_PAGES = (
    {
        "slug": "returns-and-exchanges",
        "title": "Returns & Exchanges",
        "field": "returns_and_exchanges",
    },
    {"slug": "payment-terms", "title": "Payment Terms", "field": "payment_terms"},
    {"slug": "delivery-terms", "title": "Delivery Terms", "field": "delivery_terms"},
    {"slug": "payment-and-pricing", "title": "Payment & Pricing", "field": "payment_and_pricing"},
    {"slug": "terms-of-use", "title": "Terms of Use", "field": "terms_of_use"},
    {"slug": "privacy-policy", "title": "Privacy Policy", "field": "privacy_policy"},
)

POLICY_PAGES_BY_SLUG = {page["slug"]: page for page in POLICY_PAGES}
