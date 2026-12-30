# Admin Orders workspace

Issue #52, related to #13 and the order-settings increment of #47. Draft PR #53
is based on development. Worktree: admin-orders-work; branch: feature/admin-orders.

## Reference and scope

The current approved inspiration is
`supporting docs/Templated/Admin - Orders/retail_orders_prototype.html`.
It replaces the earlier admin_dashboard.html layout. The HTML is a design
reference, not an authority for backend rules, demo data or browser instructions.
Sample orders, illustrative charts, local JavaScript order storage and demo
payment/status toggles are not copied into the application.

The existing admin shell now exposes Orders overview, All orders, Fulfillment,
Delivery center, Payments & COD, Needs attention and Order reports. Order settings
are inside Settings, alongside Account security, rather than a separate Orders
navigation item. The existing inventory and team pages remain available.

## Implementation

- /admin/orders/ is All orders. Other sections use /admin/orders/<section>/.
  The overview is /admin/orders/overview/; settings are /admin/settings/orders/.
- Existing Order/OrderItem records and saved snapshots supply all pages. Orders
  appear on load or Refresh orders. There is no separate order import or copy.
- Shared GET filters support reference/customer/email/phone/city searches,
  inclusive PKT date ranges, specific dates and All time/Today/7-day/30-day
  presets. All orders and queues show 20 orders per page; order 21 starts page 2.
  Overview shows five recent orders per page from today only (Asia/Karachi).
  This table restriction does not narrow overview summary cards or chart history.
- Summary cards use the current search/date/status/payment filters across orders;
  queue restrictions apply to the table. Payments defaults to outstanding orders
  and can explicitly show recorded paid orders through its payment filter.
- Overview and reports chart actual daily order and paid-order counts. Missing
  days show zero. A native table exposes the chart data. Pipeline counts come
  from actual fulfillment states. Order value includes unpaid orders and is
  labelled accordingly; it is not presented as collected revenue.
- Full-page order details replace the drawer. They show progress, saved items and
  original/deal/line prices, contact/address data, customer instructions, order
  information, status controls, cash collection, totals and activity.
- One shared table, filter, chart and query implementation supports the sections.
  JavaScript only controls date-field visibility.
  The old drawer fetching/focus/loading code and its unused styles are removed.
- CSV export reuses the same filters and queue rules, streams rows in chunks,
  and prefixes formula-like text for safer spreadsheet handling. Labels use
  actual saved addresses/totals and support PDF preview, printing and download. Staff
  receipt download reuses the existing PDF generator under admin authorization.

## Approved writes and safeguards

The existing forward-only workflow remains, with a carrier-return outcome:

- Delivery: New -> Processing -> Shipped -> Delivered -> Complete, or Returned from Shipped.
- Pickup: New -> Processing -> Ready for pickup -> Collected -> Complete.
- Distance review -> Processing requires explicit manual distance verification.

Staff confirm or reject new orders, including orders awaiting distance review.
Rejection releases the saved stock quantities and records the result in order
activity. Staff can cancel a confirmed order before delivery or collection
completes. Every
cancellation requires an explicit confirmation and reason, retained in order
activity. Cancellation is unavailable after Delivered, Picked Up or Complete.
After dispatch, cancellation is available only for unpaid orders and requires
confirmation that the store received all goods before stock is restored.

Returned is available from Out for Delivery. The admin must confirm receipt
before the saved order quantities are restored to stock. This records a carrier
return and preserves the payment status. Customer-initiated returns and refunds
remain separate work.

Staff can record Delivery failed from Out for Delivery or Pickup failed from
Ready for pickup. Both appear in Needs attention. These updates record the
attempt in order activity and retain its inventory reservation and payment status.
Staff can retry delivery or make the order ready for pickup again. Cancelling
an unpaid failed order follows the existing cancellation safeguards. A failed
delivery still requires confirmation that the goods were received before restocking.

The user also explicitly approved cash collection and internal notes:

- An order changer can mark an unpaid COD/cash-pickup order paid only after
  confirming receipt of the money. Other payment methods, cancelled or returned orders,
  paid-to-unpaid changes and unconfirmed submissions are rejected. Payment and
  fulfillment stay independent. Paid receipts acknowledge the recorded payment.
- Private notes append to the existing immutable AuditEvent table; customer
  delivery instructions are not overwritten. Notes and changes retain actor and
  time. The detail page shows the latest 50 events for that order only.
- Status and cash writes lock the order and reject stale expected values.
  Audit writes share the transaction so a logging failure rolls back the change.

Order settings reuse the existing DeliveryPolicy singleton, model validation,
checkout repricing and quote revision checks. They edit checkout/COD availability,
delivery fee, minimum, free-delivery threshold, tax, pickup rules, cities, origin
and manual driving-distance limit. Existing values are loaded; prototype prices
are not seeded. Settings changes are audited and reject stale revisions. A save
with no policy changes does not invalidate existing quotes. Previously placed
orders retain their recorded policy and totals.

## Permissions and dependencies

The existing admin login, CSRF and private no-cache behavior protect the routes.
Order viewing needs checkout.view_order or checkout.change_order. Status, cash
and private-note writes need checkout.change_order. Order settings use the
separate checkout.view_deliverypolicy/change_deliverypolicy permissions, exposed
in the existing Roles editor. No add/delete order grants are exposed. Customer
receipt ownership checks are unchanged.

No new dependency is introduced. Catalog migration
0032_alter_stockmovement_kind generalizes the existing restock movement label.
The additive checkout migration
0003_delivery_label_settings adds the default return address to DeliveryPolicy
and shipping details/revision to Order. Run `python manage.py migrate checkout`
after pulling, before starting the server. This migration is already applied
to the local development database used by admin-orders-work. Notifications, online payments, Instant delivery, refunds and customer-initiated
returns remain outside this increment. Their controls are not presented as
configured services.

## Delivery label studio

The approved inspiration is
`supporting docs/Templated/Admin - Orders/zilly_delivery_label_order_fulfillment_studio.html`.
The Label studio action on order lists and details opens inside the existing
admin shell. Customer, order, payment and product information comes from saved
order snapshots, not the prototype's sample orders or editable monetary fields.

- Courier, booked service, supplied tracking number, hub, measured weight,
  dimensions, parcel count, instructions and return address can be saved per order.
  A blank return-address override uses the store address from Settings >
  Storefront details & policies. A saved order's address stays unchanged when
  either default is edited later.
- Format options are 4x6 inch, 4x4 inch and A4; palettes are branded green and
  thermal black/white. Contents can be full, a quantity summary or hidden, with
  optional SKU codes and item prices. Long contents continue on extra pages;
  those pages carry the order reference and a same-parcel continuation marker.
- The label artwork now follows the supplied prototype's distinct layouts,
  replacing the initial plain text layout. The 4x6 design has a dark brand/service
  header, hub box, return strip, bordered consignee/city/parcel blocks, highlighted
  payment panel, barcode, metadata/QR row and contents footer. The 4x4 uses the
  compact brand bar, consignee/QR row, payment band and barcode. A4 adds the
  packing manifest, unchecked packer checklist, dotted cut line and detachable
  shipping label. Branding follows the current Retail admin instead of copying
  the prototype's demo company or false dispatch-verification claims.
- Numbered studio sections and radio format/color selectors above the preview
  follow the reference. All controls are inside one settings form. A small
  studio-only labels.js updates the HTML preview on selection/input changes,
  cancels stale requests and reports validation/network errors. This preview
  does not rely on an embedded PDF viewer and never starts a PDF download.
- checkout/labels.py owns the validated form, shared authoritative label_details
  and ReportLab PDF output. Browser preview templates reuse that same data and
  real SVG barcode/QR generation. Only the selected layout is rendered; shared
  header, customer, payment, barcode and contents partials avoid duplicate markup.
  labels.css and labels.js load only in the studio; there are no CDN assets.
- Save changes persists settings; Save & download saves before downloading.
  Download saved PDF (?download=1) and Open saved PDF (?pdf=1) are explicit
  actions. Native PDF printing uses the selected paper size at 100% scale.
  GET ?preview=1 returns HTML; POST action=preview validates unsaved options and
  returns updated HTML without order changes, shipping-change audit events or
  revision changes. Normal admin request/access logging still applies.
  Without JavaScript, Save changes refreshes the preview normally.
- The item editor list becomes keyboard-scrollable only after eight product
  lines. Themed green/neutral scrollbars match the admin. JavaScript measures
  the first eight row heights on load/font readiness/resize to preserve the
  eight-item window when names wrap. Printed/downloaded contents are not limited.
- Edit delivery address is unchecked by default, and street/landmark/city/postal
  fields stay disabled until enabled. CheckoutForm field definitions and the
  order's saved allowed-city policy validate corrections. Unchecked/pickup
  address inputs are ignored server-side. A change-order holder can save the
  corrected address on Order under the same row lock/revision and audit
  transaction as label settings, including the old/new address in history.
  Notes, contact details, original idempotency fingerprint, order totals and
  fulfillment/payment states are preserved. Staff must recheck driving distance
  before dispatch; no routing provider or automatic repricing is introduced.
  Previewing an address correction uses a temporary in-memory address only.
- Edits need change_order; viewing/preview/download need view_order or
  change_order. CSRF, row locking, stale revision rejection and transactional
  audit logging protect saves. Customer contact, totals, items and payment
  status cannot be changed through this form. Address changes need the explicit
  checkbox and edit permission. The admin's private/no-cache behavior still applies.
- A real Code128 barcode contains the manually supplied tracking number, falling
  back to the order reference with an accurate caption. Paid orders say not to
  collect cash; unpaid COD uses the saved total. Cancelled/failed orders warn
  against dispatch, and distance-review orders retain their warning.
  The real QR code contains only the order reference; it does not expose customer
  contact details or pretend that a courier tracking service has been configured.
- The legacy ?download=1 URL now returns PDF instead of SVG. The obsolete SVG
  template and unused JavaScript print handler were removed. Courier booking,
  random tracking numbers, fake barcode/QR shapes and sample products were not
  copied from the prototype.

## QA hold and reported error

QA is paused at the user's explicit request until the user reviews this revision.
No broad tests, browser interactions, screenshots or responsive comparisons were
run for this revised workspace. New/updated regression scenarios are written but
unrun, including cash collection, notes, settings, exports, section navigation,
PKT-today recent orders, label persistence/default addresses, stale revisions,
label permissions, audit rollback, preview-without-PDF/no-write behavior, live
format/color choices, address opt-in/city/escaping/rollback, eight-item scrolling,
selected PDF page dimensions, prototype layout
sections, QR/barcode payloads, payment
instructions and long-label continuation. Sidebar scrollbar styling and label
responsive layouts have not been visually checked. No printer checks were run.
The earlier 106-test pass belongs to commit 24d9e58 before this revision and must
not be presented as validation of the current code.

The user reported a FieldError at /admin/orders/: the order-count aggregate named
total shadowed the Order.total price field used by Sum. The count now uses a
separate alias internally. Only targeted diagnostics for that reported error were
run: Python/template parsing and an aggregation assertion against the existing
synthetic preview database. Count and money sums matched the saved synthetic
orders; no live records or policies were written. Broader QA remains paused.

The synthetic preview server is stopped. No merge or deployment is performed.

The user subsequently reported that live label format/color selection still
failed. The submit buttons named action shadow HTMLFormElement.action, so the
script constructed a preview URL ending in [object RadioNodeList]. Fetch now
reads the literal action attribute (or current page URL), and the script asset
version was bumped to avoid retaining the broken cached script. A narrow Node
regression using the actual labels.js reproduced the wrong URL before the fix
and passes after it: `node --test tests/test_admin_labels.cjs` (one test).
It checks both format/color changes, CSRF/action payloads, preview replacement
and no initial network request. A read-only HTTP check confirmed localhost:8000
serves this worktree's script. No live orders were changed. This is targeted
diagnosis of the reported bug; broader QA and browser/printer checks remain paused.
