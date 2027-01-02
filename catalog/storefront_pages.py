import re

from django.utils.html import escape, format_html, format_html_join
from django.utils.safestring import mark_safe

STORE_NAME = "Shera Store"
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


def policy_html(text, storefront):
    """Show the headings, bullets, bold text and [placeholders] used in the saved policies."""
    details = {
        "Store Name": STORE_NAME,
        "Date": f"{storefront.updated_at:%d %B %Y}".lstrip("0"),
        "Contact Number": storefront.store_phone,
        "Store Address": " ".join(storefront.store_address.split()),
        "Support Email": "",
    }

    def inline(line):
        for name, value in details.items():
            line = line.replace(f"[{name}]", value)
        return mark_safe(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(line)))

    html = []
    paragraph, bullets = [], []

    def finish():
        if paragraph:
            html.append(format_html("<p>{}</p>", mark_safe("<br>".join(paragraph))))
        if bullets:
            items = format_html_join("", "<li>{}</li>", ((item,) for item in bullets))
            html.append(format_html("<ul>{}</ul>", items))
        paragraph.clear()
        bullets.clear()

    for number, line in enumerate(text.strip().splitlines()):
        line = line.strip()
        # Leave out a contact line while the store has not entered that detail.
        if any(f"[{name}]" in line and not value for name, value in details.items()):
            continue
        heading = re.fullmatch(r"(#{1,3})\s+(.+)", line)
        if heading:
            finish()
            # The page already shows its title, so skip the title inside the text.
            if number or len(heading[1]) > 1:
                tag = mark_safe("h3" if len(heading[1]) == 3 else "h2")
                html.append(format_html("<{0}>{1}</{0}>", tag, inline(heading[2])))
        elif line.startswith(("- ", "* ")):
            if paragraph:
                finish()
            bullets.append(inline(line[2:]))
        elif line:
            if bullets:
                finish()
            paragraph.append(inline(line))
        else:
            finish()
    finish()
    return mark_safe("".join(html))
