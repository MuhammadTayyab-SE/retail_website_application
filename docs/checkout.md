# Storefront checkout

## Scope and decisions — 2026-11-01

Reference: user-provided `supporting docs/Templated/checkout/zilly_checkout_page.html`,
used as layout inspiration. Existing storefront header, footer, fonts, green
palette, cart images and product prices are reused; no Tailwind CDN or mock order
data from the reference is imported.

The user authorized real order placement, backend/schema changes, guest checkout
and existing signed-in accounts. Online gateway integration is deferred until a
provider is selected. Cash on delivery and retailer-configured manual Bank
Transfer are available; Bank Transfer is not a payment gateway integration.

Approved initial local rules:
- Lahore only, case-insensitive city matching.
- Minimum discounted product subtotal for Standard delivery: PKR 1,500.
- Delivery fee: PKR 200; free delivery at subtotal >= PKR 5,000.
- Added tax: 0 percent.
- Store Pickup is enabled, free, with no minimum or delivery-address requirement.
- Instant delivery is not offered in the checkout UI.
- Delivery limit: 10 km driving distance from the user-provided store coordinates.
- Routing provider deferred. User explicitly approved accepting Lahore orders
  for manual distance verification. These orders have status `delivery_review`,
  explained before submission and on the private confirmation page. The code does
  not substitute straight-line distance or claim the driving distance is verified.

All values live in the retailer-local DeliveryPolicy record, not templates or
JavaScript. Coordinates and the initial rules file remain in ignored local
configuration. Admin controls manage checkout rules and Bank Transfer details
under Order settings; routing/payment gateway integrations remain backlog items
in `docs/tickets/CHECKOUT-FOLLOWUPS.md`.

## Behavior and integrity

The floating drawer links to `/checkout/`. The checkout keeps the storefront
header without the footer. The two-column layout becomes a single column on
tablet/mobile. Contact and address fields, delivery/pickup, payment method,
server-quoted order summary, free-delivery progress and confirmation are
implemented. Below-minimum and out-of-area quotes retain the server-priced summary
with an eligibility message while blocking submission. A browser cart preview is
rendered before the quote so a network failure cannot leave a blank summary;
unverified charges are labelled Pending.

The order-summary card follows the supplied Cart Item reference: photo/name,
struck-through original price where discounted, current price, compact quantity
stepper, trash-icon deletion and Clear All. These controls edit the shared cart
and trigger a new authoritative quote. Stock limits account for other variants of
the same product. Extra measuring-unit labels are omitted; catalog product names
and pack sizes are preserved. Eligible delivery and pickup shipping display Free,
and zero tax is hidden. Coupons are described under
[Coupons](#coupons). View cart opens the shared drawer; Place order submits the
existing checkout form. No security/encryption claims are copied from the reference.

Cash on Delivery (COD) is offered according to `cash_on_delivery`. Bank Transfer
is offered only when enabled and the bank name, account title and account number
are nonblank. Selecting it shows the admin-managed bank details and the "Enter
transaction ID" button; the transaction-ID dialog opens only when that button is
clicked (or if submission without an ID is attempted), not when Bank Transfer is
selected or restored on page load. Until a nonblank transaction ID is saved, the
summary blocks placement; cancelling leaves Bank Transfer selected without
allowing the order to proceed. Card and mobile-wallet previews, along with
Instant delivery, were removed.

The browser sends catalog IDs and quantities; client names, prices, discounts and
totals cannot set order amounts. The server validates product/variant visibility,
aggregates stock across variants, applies existing catalog sale prices, and
calculates policy charges using Decimal. A signed 15-minute quote is checked again
against current values at placement. Changed charges require customer review.

For Bank Transfer, the server re-checks policy availability and requires a
nonblank truncated transaction ID; it stores the trimmed value on the order and
includes it in the request fingerprint. Non-bank methods clear any submitted
transaction ID before persistence/fingerprinting. Cash-on-delivery and Bank
Transfer orders both start unpaid; staff cash collection remains limited to COD
orders. Receipts, PDFs and admin order detail display the Bank Transfer
transaction ID; Bank Transfer payments are shown as pending verification.

Order creation, immutable item/address/price/policy snapshots, and stock allocation
commit atomically. Product rows are locked in deterministic order. A unique
idempotency key and request fingerprint prevent duplicate/replayed submissions.
Each checkout form has its own key; opening another tab does not invalidate it.
Order items are inserted together, and stock is updated once per product even
when the order contains several of its variants. Failures roll back all writes.
Cash-on-delivery orders remain unpaid. Successful checkout removes purchased
quantities from the tab cart, retaining items added while the request was pending.

Confirmation URLs use random UUIDs and also enforce account ownership or the
guest's server-side browser session. Other accounts/browsers receive 404.
Endpoints require CSRF protection and private responses are not cacheable.

Placed orders persist in PostgreSQL. Unplaced carts still use browser-tab storage;
durable guest/account carts and registration are separate scope, not claimed here.
Order processing/cancellation/restocking/notifications require the follow-up work.

## Confirmation receipt and PDF download

The updated user-supplied confirmation reference is implemented as a complete
receipt page: order ID/date (Asia/Karachi), customer and address details,
delivery/pickup, actual payment/order status, item names/SKUs/quantities, regular
and discounted unit prices, line totals, original total, item savings, net
subtotal, shipping/pickup, tax and amount payable. It uses saved order snapshots,
so later product edits cannot change the receipt. No email/WhatsApp notification,
paid status, merchant street address or pickup time is invented from demo content.

Download PDF returns an attachment from
`/checkout/orders/<public_id>/receipt.pdf`. The same account/guest ownership check
protects both HTML and PDF, with no-cache headers and 404 for other viewers.
ReportLab generates an actual PDF using the existing local Inter font, wrapped
tables, repeated table headings and numbered pages for long orders. A separate
Download PDF is the receipt export action. The Print receipt button has been removed;
the print stylesheet still supports the browser's built-in print command.
The receipt loads only its own styles and the existing Inter font stylesheet;
it does not load storefront/plugin CSS or an icon font.

ReportLab is a locked runtime dependency; pypdf is a locked test dependency.
Run `uv sync --frozen` when updating an existing environment. No additional schema
migration is needed for receipt export. PDFs are streamed without saving customer
receipt files to the server's public/static directories.

Six PDF/receipt tests verify download headers, contents and totals, immutable
prices, special characters, pagination, manual/pickup status and ownership.
PDF text/structure was checked programmatically. Browser/PDF visual rendering
and screenshots were not performed, following the user's visual-QA hold.

Receipt pricing columns distinguish the original saved price (plain text without
strikethrough), the discounted payable price when there is a deal, and the saved
line total (payable price multiplied by quantity). Non-discounted products show
a dash in Price after deal and use the original price for the line total. The PDF
uses the same distinction. A seventh
receipt test checks discounted and regular product columns explicitly.

## Local setup

Worktree: `checkout-work`, branch `feature/storefront-checkout`, based on the
cart feature so it includes the shared drawer work. Keep `.env` ignored and set
MEDIA_ROOT to the existing development media directory.

```powershell
.venv\Scripts\python.exe manage.py migrate checkout --noinput
.venv\Scripts\python.exe manage.py configure_checkout .local/checkout-rules.json
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

The ignored rules JSON must explicitly contain enabled, delivery_fee,
free_delivery_threshold (null disables the promotion), minimum_order, tax_rate,
allowed_cities, cash_on_delivery, origin_latitude, origin_longitude,
delivery_radius_km and distance_verification. The supported interim mode is
`manual`. Configuration is validated before being saved. No production defaults
or enabled rules are seeded by the migration. Missing/disabled policy closes
checkout. The user-approved local policy has been applied to `pg_retail_dev`.
The JSON also requires pickup_enabled, pickup_fee and pickup_minimum_order.
Migration `checkout.0002_deliverypolicy_pickup_enabled_and_more` adds the dynamic
pickup fields and order fulfillment method. It has been applied locally.

## Validation

The Validation section below records the original 2026-11-01 checkout delivery.
Current regression evidence is recorded in the latest dated section at the end.

Tests use synthetic data in disposable PostgreSQL database
`test_checkout_20261101`; the test runner creates and destroys it. No test orders
were placed in the development catalog.

- 32 Django tests: receipts/PDF downloads, authoritative prices, fees/thresholds, minimum/city checks,
  manual review, contact validation, CSRF, account/guest isolation, immutable
  snapshots, changed-price rejection, idempotency and rollback, and two concurrent
  order scenarios (last-item competition and duplicate submission).
- 20 Node checks: cart behavior, checkout submit routing, summary preservation on
  eligibility/network errors, empty-cart recovery and pickup field handling.
- JavaScript syntax, migration drift, Django system and scoped whitespace checks.
- Browser interaction, visual QA and screenshot comparisons were not run, per the
  user's explicit visual-QA instruction. No full application regression signoff.

User-approved local schema/configuration is enabled. No merge or deployment is
performed by this implementation.

## Ponytail review, 2 November 2026

Reviewed PR #50 and its connected cart, pricing, ownership, stock, receipt and
configuration code. Assumed a retailer storefront with concurrent customers,
bounded carts of at most 100 rows, and a retailer-local PostgreSQL database.

- Fixed a second checkout tab invalidating the first tab's submission key.
  UUID validation, signed quotes, CSRF, ownership checks and idempotent replay
  protection remain in place.
- Removed 39 unused stylesheet references from the receipt, avoiding 2,464,504
  raw CSS bytes before compression/cache effects. This is a source-size count,
  not a browser timing measurement. The receipt now has two stylesheet links.
- Batched item inserts and combined variant stock deductions per product;
  locked product queries fetch IDs instead of unused full product records.
- Removed duplicate quote calculations, redundant empty-summary rendering,
  unused receipt button styles and the print-action wrapper. Fixed scoped lint
  errors and corrected the stale print-button documentation.
- Added checks for two checkout tabs, grouped variant writes, out-of-area
  summary preservation, and rollback after stock writes if item insertion fails.

Validation initially found an existing homepage fixture failure: its sale product
omitted discount_percentage. The test's source from the PR base branch reproduced
the same failure. The fixture now supplies a valid discount without changing
catalog behavior. The checkout, receipt, homepage, shop and product test suites
pass all 61 tests. All 20 Node cart/checkout checks pass. Scoped lint/format
checks, migration drift, local font references and whitespace checks pass.

No browser performance measurements, visual comparisons, production load tests,
merge or deployment were performed. This is a scoped regression run, not a full
application regression signoff.

## Checkout refresh and Bank Transfer, 26 December 2026

Scope: keep the current Shera Store visual style, retain the storefront header
without the checkout footer, remove the Instant delivery and card/wallet payment
previews, add admin-configurable Bank Transfer details, and require a transaction
ID through a checkout dialog before a Bank Transfer order can be placed.

Implementation:
- `DeliveryPolicy` stores `bank_transfer_enabled`, `bank_name`,
  `bank_account_title`, `bank_account_number`, `bank_iban` and
  `bank_instructions`; Bank Transfer is available only when enabled and the bank
  name, account title and account number are nonblank.
- `Order.payment_transaction_id` stores the trimmed transaction ID for Bank
  Transfer orders. Migration: `checkout.0008_deliverypolicy_bank_account_number_and_more`.
- Admin Order settings exposes the bank fields with conditional validation and
  audit records. Admin order detail and customer receipts/PDFs display the saved
  transaction ID where relevant; the admin order list labels Bank Transfer orders
  as Bank Transfer.
- Checkout offers COD according to policy and Bank Transfer when configured.
  Bank Transfer shows the bank details and an "Enter transaction ID" button that
  opens the transaction-ID dialog; selecting Bank Transfer or loading checkout
  with it already selected does not auto-open the dialog. Submission is blocked
  until a nonblank ID is saved, with server-side form and service checks as the
  authority. The redundant "Home / Shop / Checkout" breadcrumb strip below the
  storefront header was removed so checkout has one top navigation bar. Refreshed
  `checkout.css` keeps the storefront green palette and uses a two-column layout
  at desktop and one column at tablet/mobile.

Reference limitation: the Zilly checkout reference HTML was not available in the
workspace or the previously supplied local path, so the page follows the recorded
layout structure and the current Shera Store header/palette rather than a fresh
pixel comparison against the reference file.

Validation evidence for this refresh:
- `uv run --frozen python manage.py test --verbosity 1 --noinput`: 418 Django
  tests passed on the disposable PostgreSQL test database.
- `node --test tests/test_checkout_ui.cjs`: 9 checkout UI checks passed.
- `manage.py check`, `makemigrations --check --dry-run`, `git diff --check`, and
  Ruff check/format on the changed Python files passed. The repository-wide Ruff
  check still reports pre-existing line-length findings in unrelated test files.
- Headless Chromium (Playwright) checks against a local server at 1440px, 768px
  and 390px wide: no horizontal overflow; two columns at 1440px and stacked at
  768/390px; header present and footer absent; removed options absent; Bank
  Transfer details shown; dialog open/cancel/empty-save/Enter-save behavior;
  Place order blocked until the ID was saved. At 1440px the order POST was
  intercepted to verify `payment_method=bank_transfer` and the transaction ID in
  the payload, so no development order was created. Temporary Bank Transfer test
  settings in the local development policy were restored afterwards.

## Review step before order placement, 26 December 2026

Scope: add a Review page after Checkout and before the final confirmation, while
keeping the existing storefront header and the confirmation footer.

Implementation:
- Checkout no longer places the order directly. The checkout form posts validated
  details, the current cart, and the signed quote to `/checkout/review/`, which
  stores a server-side review draft in the session after authoritative validation.
- `/checkout/review/` renders contact information, delivery address, delivery or
  pickup method, payment method, Bank Transfer transaction ID when present, ordered
  items, item discounts when present, delivery fee, and grand total.
- The customer must agree to Terms & Conditions and Return Policy before placing
  the order. The Place order action posts only agreement flags; the server places
  the order from the validated session draft and revalidates payment rules, stock,
  pricing, delivery charges, and the accepted quote before reserving stock.
- Checkout, Review, and confirmation use a four-step progress bar:
  Cart -> Checkout -> Review -> Complete. Completed steps are green, the current
  step is highlighted, and the final confirmation marks Complete as green.
- Review keeps the storefront header and omits the footer. Confirmation remains
  step four and retains its existing footer and receipt content.
- Successful placement clears the purchased cart quantities from browser storage on
  the Review page and redirects to the existing confirmation URL.

Validation evidence:
- `uv run --frozen python manage.py check`
- `uv run --frozen python manage.py makemigrations --check --dry-run`
- `uv run --frozen python manage.py test tests.test_checkout tests.test_deals tests.test_storefront tests.test_receipts --verbosity 1 --noinput`
- `uv run --frozen python manage.py test --verbosity 1 --noinput`
- `node --test tests/test_checkout_ui.cjs`
- `uv run --frozen ruff check` / `ruff format --check` on changed Python files
- `git diff --check`
- Headless browser verification at 1440px, 768px, and 390px for checkout ->
  review -> confirmation, including agreement gating and the four-step progress bar.

## Coupons

Admins manage coupons under Catalog > Coupons (`checkout.Coupon`): code, title,
description, percentage off and an active switch. Codes are stored in capitals and
matched without regard to case. Role permissions for coupons are assignable to workers.
The list and form share the Brands page styles, and the list has a switch that turns a
coupon on or off without opening it.

- One coupon can be used per order. The percentage comes off the item subtotal, not
  the delivery or pickup fee. Tax is charged on the discounted amount.
- Minimum order and free delivery are checked against the subtotal before the coupon.
- Bundle deals are discounted only when the deal has "Allow additional discounts" on.
- The quote endpoint takes `coupon_code` and returns `coupon`, `coupon_discount` and
  `coupon_error`. An unusable coupon never blocks the quote; it is reported and left out.
- The coupon is part of the signed quote and is checked again at review and placement.
  If it was changed, switched off or deleted in the meantime, the order is refused and
  the shopper sees the refreshed total first.
- Orders keep `coupon_discount` and a `coupon_snapshot`, so editing or deleting a coupon
  never changes a past order. `subtotal` stays the amount before the coupon.
- Reports > Coupon performance shows active coupons, how often each was applied, the
  discount given and the orders behind it. It needs both coupon and order view access.
  Cancelled and rejected orders are listed but not counted in the uses or money figures. Orders are
  matched by the saved code, so deleted coupons keep their history, and a new coupon
  that reuses a code is counted together with the old one.
- Order lists, order pages, labels, receipts, the CSV export, customer order history
  and signed-in tracking show the coupon. Guest tracking still shows status only.
- A coupon can have a total limit and a limit per customer; blank means no limit. Cancelled
  and rejected orders give their use back. Placing an order locks the coupon row, so orders
  at the same moment cannot pass a limit. The same account, email (any case) or phone number
  is the same customer. A guest's limit is checked once they have entered contact details.
- Uses are counted by the code saved on orders, so changing a coupon's code starts a new count.
- Expiry dates are not implemented.
