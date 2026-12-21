# Weight-based products delivery plan

Proposed for approval against `development` at `c7fb21c`. This plan covers
loose products purchased at an exact selected weight. Fixed-weight packages
can continue to sell by Each.

## Findings from the current code

| Area | Evidence and implications |
| --- | --- |
| Catalog and SKU | CINV-01 supplies the optional Brand association. CINV-02 supplies the durable SKU allocator, registry and history. `catalog/models.py` and `catalog/product_admin.py` use a default `ProductVariant` for a simple product. Reuse that row as the single weight SKU and keep its photos. Existing product constraints allow additional variants even when a SKU uses KG. |
| Inventory | `InventoryBalance`, `StockMovement` and `catalog/inventory.py` already provide one balance per SKU, reserved stock, availability, low-stock thresholds, operation keys, and locked updates. KG currently uses decimal kilograms at 0.1 kg precision. Balance and ledger constraints must change together with their readers and writers. |
| Pricing | Variants have regular and active sale prices. `checkout/services.py` multiplies the selected price by quantity and applies existing PKR cent rounding. No shared percentage/fixed campaign or tier-priority engine was found in the reviewed catalog and checkout paths. Banner publication schedules manage artwork and are separate from pricing. |
| Storefront and cart | Home, Shop, product detail and similar products use server-rendered cards. `catalog/static/catalog/cart_quantity.js` and the browser cart currently use tenths-of-a-kilogram ticks. The new selection rules need a consistent representation across these surfaces and old browser carts. |
| Checkout and orders | The quote and place endpoints reprice server-side. Placement uses signed quotes, an idempotency key, row locks and a single order deduction per SKU. `OrderItem` holds price and quantity snapshots. There is a reserved balance field, but placement deducts immediately. The reviewed ledger has no cancellation restoration kind or writer. |
| Admin and reporting | Keep Basic Info, Variants, Photos and Availability. Reuse the inventory overview, adjustments and history, existing checkout summaries, admin order views, receipts and labels. Mixed item/weight quantities already have separate summary paths that need to recognize canonical grams. |

## Proposed data and request contracts

- Use Each and Weight as product inventory types. Keep the existing default
  SKU row for Weight with exactly one SKU and balance per product. Reject
  extra variant creation on the server, including direct admin requests and
  concurrent writes. Keep sufficiently simple invariants in database
  constraints and enforce cross-row invariants in locked writes.
- Store weight quantities as integer grams on SKU purchase configuration,
  balances, movements and new order lines. Keep whole units for Each.
  Use an exact decimal parser at input boundaries. Reject fractional grams,
  out-of-range values, and nonpositive purchase weights. Stock adjustments
  may be signed, while physical and reserved balances must stay nonnegative.
  Validate `weight >= minimum` and `(weight - minimum) % increment == 0`.
  Deduplicate presets by canonical grams and sort them ascending. A preset
  may exceed today's stock in admin and be disabled in the storefront.
- Add explicit pricing-unit metadata to the existing SKU price fields and
  persist weight rules scoped to that SKU. A rate per KG is multiplied by
  grams and divided by 1,000. A rate per G is multiplied by grams. Apply
  discounts at exact Decimal precision, then round the final line with the
  existing PKR rule. Snapshot the purchase quantity and unit, regular and
  applied rates, pricing unit, discount basis/amount or rule identity, and
  final line total in the order. Historical documents use snapshots.
- Use forward migrations. Inspect existing KG SKUs, balances, movement history
  and orders using a read-only preflight before choosing the conversion path.
  Convert unambiguous KG values exactly, including archived history where
  applicable, and preserve historical unit rates and line totals. Keep the
  existing 100 g purchase behavior for eligible migrated SKUs unless changed
  through an approved configuration. Flag ambiguous or multi-variant KG
  products for review. Check capacity before converting existing decimals to
  integers. Never interpret a stored legacy `1.25 kg` as `1.25 g` or
  reinterpret an Each value as weight.
- Keep the current Shop, product detail, admin, quote and place routes. Add
  inventory type, pricing unit, canonical available stock, minimum, increment,
  permitted presets and custom-weight support to the applicable storefront
  data. Customer-facing product cards show an explicit per-unit rate. Weight
  quick-add opens the selector, while Each keeps the existing quick-add flow.
  For preset-only products, availability also requires an eligible preset
  that fits the available stock.
- Keep Each quote/place payloads compatible. Propose an explicit
  `weight_grams` integer field for weight lines alongside the existing
  product/SKU line identity. The server derives the inventory and pricing
  types from the SKU. Reject ambiguous combinations of weight and legacy
  quantity, and explicitly convert or refresh old KG carts. Quotes return
  canonical quantity, display label, pricing unit, rate, applied discount and
  totals. Currency values use decimal strings. Preserve current validation
  and stale-quote responses. Checkout accepts a signed quote and recomputes
  quantity eligibility, availability, pricing and totals under existing locks.
- Show quantity-tier pricing once a valid weight is selected. Preserve the
  existing Shop and banner filters and unit-rate presentation in the MVP.
  A change to compare minimum buy-in across differently priced units would
  require a separate acceptance decision.
- Keep one writable inventory path and one authoritative pricing calculation.
  Keep new weight configurations out of the live purchase flow until the
  corresponding SKU, stock, pricing, cart and checkout paths are integrated.

## Decisions to confirm

1. **Legacy KG configurations.** Preserve unambiguous single-SKU KG
   products with their existing 100 g purchase behavior. Hold incompatible
   multi-variant KG products for retailer review of each SKU and its history
   before converting it. Confirm disposition after the read-only preflight.
   No data reset or destructive migration is approved by this plan.
2. **Discount precedence and basis.** Apply one eligible discount
   per SKU line, choosing the lowest final price, with explicit priority and a
   stable tie-break when prices match. Evaluate thresholds on the combined
   SKU weight. Standard fixed discounts use the configured pricing unit.
   Weight tiers can explicitly use per-unit or per-line fixed amounts. Keep
   configured activation and time windows and floor discounts at zero.
   Confirm this policy before WINV-05 implements tiers.
3. **Cancellation restoration.** Keep immediate deduction and
   restore only on an eligible staff cancellation before fulfillment begins,
   once per original deduction. Confirm the eligible order states and the
   action for failed delivery or already-picked orders. Preserve existing
   Each behavior and leave reservations, refunds and actual-weight
   adjustments outside this increment.

## Tickets and implementation sequence

Keep the nine WINV tickets. Run **01 → 02 → 03 → 05 → 04 → 06 → 07 → 08 → 09**
with one active implementation ticket and one focused draft PR per ticket.
WINV-04 adds WINV-05 as a dependency because a dynamic selector needs the
real pricing contract. WINV-08 and independent QA are release gates for the
integrated feature.

| Ticket | Dependencies | Acceptance and verification |
| --- | --- | --- |
| **WINV-01 — Models, units and validation** | Current CINV foundations | Define Each/Weight, canonical grams, explicit units, default SKU invariants and forward migration/preflight. Prove 1 kg → 1,000 g, 0.25 kg → 250 g and 1.75 kg → 1,750 g. Reject fractional grams, overflow, invalid minima or increments and duplicates such as 1 kg and 1,000 g. Cover existing Each and unambiguous KG records, plus conflicts with multiple SKUs and history. |
| **WINV-02 — Admin product and SKU configuration** | 01 | Keep the four tabs, existing SKU allocator and gallery. Staff configure type, min/increment, presets and custom selection. Weight editor shows only the default SKU and rejects variant creation by direct request. Changing minimum/increment revalidates presets. Block type conversions that would reinterpret stock, orders, variants or stale cart entries. Keep price/stock business logic in 05/03. Test permissions, direct routes, concurrent SKU creation and Each variant/photo regression. |
| **WINV-03 — Weight stock and low-stock monitoring** | 01 | Admin can enter KG or G for opening, add, remove, set stock and thresholds. Reuse locked balances, idempotent movements, permissions and history. Distinguish out of stock, low stock, and stock below a purchasable weight. Test reservations in availability calculations, negative-stock rejection, failed adjustments, reconciliation and mixed-unit displays. |
| **WINV-04 — Customer listing and weight selector** | 02, 03, 05 | Cards label rates per kg/g consistently on Home, Shop and recommendations. Detail supports presets, optional custom KG/G entry, accessible step controls, stock messages and authoritative totals. Quick-add opens the selector. Test desktop, tablet and mobile, including stock below minimum, preset-only stock gaps and off-grid input. |
| **WINV-05 — Weight rates and discounts** | 01, 02 and approved discount policy | Extend existing pricing surfaces with unit rates, standard discounts, and active scheduled weight tiers. Use one authoritative calculation and explicit fixed-amount basis. Test PKR 100 for 250 g at 400/kg, PKR 600 for 1.5 kg at 400/kg, PKR 300 for 25 g at 12/g and PKR 175 for 500 g after a 50/kg discount on 400/kg. Cover boundaries, overlapping rules, expiry, line-vs-unit discounts, zero floor and cent rounding. |
| **WINV-06 — Cart integration** | 04, 05 | Mixed Each/Weight carts support add, edit, removal and recalculation. Merge only compatible identical SKUs and validate the aggregate against min, increment, and stock. An invalid aggregate preserves the previous valid line and explains the issue. Test duplicate 500 g adds, cases where min/increment make a sum invalid, correctly refreshed legacy carts, stale config, quote errors and discount thresholds. |
| **WINV-07 — Checkout, snapshots and stock lifecycle** | 03, 06 and approved restoration policy | Verify current rules and price under lock at placement. Save immutable snapshots and deduct once using the existing ledger. Restore eligible cancelled weight stock once, linked to the original deduction. Test 50,000 g → 48,750 g → 50,000 g, rollback, stale/replayed quotes, concurrent demand, duplicate cancellation, and historical accuracy after price edits. Protect Each checkout and existing ownership/permission boundaries. |
| **WINV-08 — Reporting and order presentation** | 07 | Show customer and admin order weights, rate basis and discounts in receipts, labels and order summaries. Report stock, adjustments, thresholds and sold quantity with meaningful units. Keep 15 items and 20 kg separate, preserve monetary totals, and test mixed orders and historical receipts with snapshots. Update relevant docs/contracts. |
| **WINV-09 — Independent QA and release readiness** | 01–08 | Verify the integrated candidate SHA on a separate checkout and disposable PostgreSQL database with a separate QA user, synthetic data and isolated media. Run forward-migration and clean-install checks, automated tests and browser journeys at about 390, 768 and 1440 px. Exercise permissions, two simultaneous customers, idempotent retries, cancellation, stale carts, stock boundaries and Each/variant/SKU/gallery/checkout regressions. Record exact SHA, results, bugs and retests. |

Fulfillment uses exactly the ordered weight. QA and the user’s review gate
release readiness. No implementation, migrations, database resets or releases
are part of this planning change.
