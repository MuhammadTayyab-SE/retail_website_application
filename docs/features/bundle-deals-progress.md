# Bundle deals implementation log

Based on development 085a018 on deal_management per owner direction. GitHub issue lookup returned 401. No DEAL tickets in docs. The supplied DEAL-01–10 brief governs. See bundle-files.txt for inherited files. No deployment, separate inventory, schedule, substitutions or new promotion system. Staff may cancel before dispatch with one restoration. Returns and refund operations deferred by owner.

## Audit before remediation
Baseline on local PostgreSQL, manage.py test tests.test_deals --keepdb, 3 passed. Migration drift check clean. Coverage limited to mixed order, disabling and admin status. PASS applies only to exercised paths.

|Ticket and requirements|Status|Evidence and defect|Severity and correction|
|---|---|---|---|
|01 Single retailer Django architecture, SKU reuse and stock movement|PASS|catalog.models, checkout.services and mixed order test use existing variant balances|Keep existing flow|
|01 Separation and reuse|PARTIALLY IMPLEMENTED|deal_admin.pricing_preview duplicates calculation, repeated select_related bypasses prefetch|Medium, share model calculations|
|02 Global switch and SKU relationships|PASS|DealSettings singleton, DealItem FK, disabled and stock tests|Keep|
|02 Labels, banner, featured selection, limits, ordering|PARTIALLY IMPLEMENTED|DealSettings fields exist, views.home02 inserts featured after limiting, raw media URL|High, order before limit and serve validated files|
|02 Migrations, constraints, images and deletion|PARTIALLY IMPLEMENTED|catalog 0028–30 and checkout 0006, SKU PROTECT, featured SET_NULL, JSON snapshots incomplete. Multiple primary photos possible|High, validate images and snapshot full breakdown|
|03 Manual state and multiple deals|PASS|DealAdmin toggle and list test|Retain permission checks|
|03 Creation, editing, SKUs, units, pricing, discount option, visibility, settings, image ordering and permissions|PARTIALLY IMPLEMENTED|Deal.clean checks old rows on edit, skips new rows. Inline validates count only. Missing quantity may crash. Preview accepts duplicates.|High, validate submitted rows and permissions|
|04 Mixed regular price, grams, stock deduction|PASS|DealItem.original_line_total and mixed quote/order test, balance.available subtracts reserved|Exercise more cases|
|04 Fixed, percentage, amount, rounding and changing prices|PARTIALLY IMPLEMENTED|Deal.selling_price clamps invalid discounts, stale price can exceed original|High, block invalid offers|
|04 Duplicate, minimum, increment, inactive items and combined demand|PARTIALLY IMPLEMENTED|Unique constraint exists, checkout skips rule revalidation and product visibility|High, recheck on purchase|
|04 Extra discounts|PARTIALLY IMPLEMENTED|Flag defaults off. No cart promotion engine in checkout.|Keep individual sale prices out of regular bundle basis. Snapshot eligibility.|
|04 Sold out visibility|FAIL|views.home02, deals and deal_detail exclude zero stock|High, show disabled cards|

## Plan and status
01–04 In Progress. Reuse catalog models, inline forms and checkout service. Verify with Django tests against isolated PostgreSQL. 05–08 pending review of inherited code. 09 deferred. 10 pending. Visual checklist follows existing sale banner, featured and compact cards, Shop filters, gallery, drawer and order line templates.

## Remediation and DEAL-05 In Progress
Six focused tests passed including price changes, mixed units and denied staff. Updated models and admin forms to validate submitted totals, preview, upload format, single primary selection and invalid stock. Reused existing stock and price methods. Homepage now applies featured priority before limiting, retains unavailable deals, renders primary image and savings, and links to filtered Shop. Shared lazy navigation and protected banner route added. Browser review pending.

DEAL-05 focused homepage test passed for limit, featured fallback, global switch and unavailable display. DEAL-06 In Progress. Shop uses existing page, query controls and 25-result pagination. Price and availability sorting/filtering evaluate matching bundles in memory because these prices depend on SKU arithmetic. Product detail uses configured unit, primary-first gallery and count selector.

DEAL-06 passed focused filter, search, removal link and sold-out detail assertions. DEAL-07 and 08 In Progress. Expanded grouped drawer and checkout rows. Server rejects component edits and malformed IDs, rechecks eligibility, signs the full snapshot and allocates cents using largest remainder. Customer and staff order pages and label contents use frozen quantities. DEAL-09 remains deferred per user.

## DEAL-10 In Progress
First full run 387 tests, three failures and one error. Updated migration coverage through checkout 0006, validated hidden weekly banner slots and kept the original 12-query budget by sharing first-page products and querying news settings inline. Fixed non-rendering inline formsets, stale dialog reference and drawer event. Focused tests include same-price substitution, shop-only purchases, shared demand and immutable snapshots. Returns remain deferred. Browser QA uses synthetic LiveServer data only.

## Final local review on deal_management

Base commit 085a018f2d09d6f405df643d62a0c5d3d255d0c7 plus working tree. See bundle-working-tree.txt for the complete file inventory, including prior changes, and bundle-files.txt for inherited files. Run from retail_website_application. No merge, push or deployment. GitHub returned 401, so issue transitions and a draft PR were not submitted. The owner requested the same branch. No commit combining other developers' edits was created.

### Acceptance checklist and updated audit

|Ticket|Local status|Evidence and residual scope|
|---|---|---|
|01|PASS for Django integration|Reused catalog, checkout, admin, SKU balances, movements and session basket. No extra production site or inventory.|
|02|PASS for exercised settings and migration paths|Singleton, labels, uploaded banner, featured fallback, protection and snapshot survival. Existing catalog migrations 0028 create settings, deal, item and photo records, 0029 adds units, 0030 enables restock movements. Checkout 0006 adds JSON snapshots. No additional schema changes. Legacy populated weight rows from 0028 would need unit review since 0029 defaults to Each.|
|03|PASS for tested admin paths|Create, edit, disable, toggle, deny unauthorized access, final submitted price validation, upload, reorder, primary selection, delete image, banner settings. Fixed hidden inline editors, staff action visibility, error tab and preview validation. No full visual admin review.|
|04|PARTIALLY IMPLEMENTED|Fixed price, percentage, fixed amount, rounding, repricing, minimum and increment, reserved stock and combined demand exercised. Individual SKU sales never stack. Eligibility is stored, but no independent coupon or extra discount engine exists. No new promotion type added.|
|05|PASS for tested behavior|Configured section, navigation, maximum, order, fallback, out-of-stock display, primary image, savings, Shop link and hidden state. A single vertical slot uses configured art or legacy left banner.|
|06|PASS for tested behavior|Removable Deals filter, name and SKU search, existing sorting and pagination, primary-first images, exact units, disabled sold-out purchases and live total. Browser coverage used synthetic deals without real artwork.|
|07|PASS for tested behavior|One cart ID per bundle, expandable contents, totals and savings, add, adjust, remove and restore. Server checks shared demand, malformed IDs, availability and component changes.|
|08|PASS for tested behavior|Locks and signed quote validation, one line for revenue, proportional cent allocation, immutable component data, expansion on checkout and order pages, packing labels, existing delivery and tax calculation. Stock restored once on staff cancellation before shipment or collection. No separate reservation system.|
|09|DEFERRED|Owner explicitly deferred returns and refunds. Snapshot allocation is retained for future work. No refund or return actions added.|
|10|PARTIALLY IMPLEMENTED|Local tests passed. Independent PR-based QA and comprehensive visual and accessibility review remain open.|

### Verification

- python manage.py test --keepdb on local PostgreSQL passed 394 tests including 15 focused deal tests. The first regression run failed 4 checks. The next passed 392 and the final run included 2 additional checks. Concurrent checkout allowed one competing order. Repeated cancellation did not replenish twice.
- node --test tests/*.cjs passed 31 tests. Four existing tests first failed for cached card controls lacking a dataset. Scoped bundle handling to deal IDs and added cart regression coverage.
- python manage.py check, makemigrations --check --dry-run and git diff --check passed.
- Local Chrome with Django StaticLiveServerTestCase, synthetic PostgreSQL fixtures and local assets passed at widths 1440, 768 and 390. Tested /, /shop/?deals=1, /deals/kitchen-bundle/ and /checkout/. Verified no horizontal overflow, See More, live total PKR 300 for two PKR 150 packs, drawer expansion, decrease, increase, remove, re-add and checkout expansion. Desktop also passed home and cross-page navigation and applying/removing Deals. No JavaScript exceptions on the final run. No production database or customer data used.
- Ruff check still reports five line-length violations in unrelated lines in catalog/admin.py, tests/test_admin_visual.py and tests/test_banners.py. Ruff format --check flags six files including existing migrations 0011 and 0022 and config/admin.py. Left unrelated code intact.
- Further review should cover live retailer artwork and very large deal catalogs. Computed price sorting loads matching deals into memory. Stored price and allocation records describe actual product consideration before tax and delivery.

### Draft PR summary

Integrate configurable weekly bundles into Django admin, storefront, Shop, cart and checkout. Validate component demand, pricing and eligibility against current SKU data. Preserve itemized order snapshots and restore stock idempotently on eligible cancellation. Keep manual returns deferred. Review against development after GitHub access is restored.

## 2026-12-25 local QA and visual data

Tested deal_management with uncommitted changes. Baseline 395 Django tests passed. After fixes, python manage.py test --keepdb passed all 397 in 97.277s including 17 deal tests. node --test tests/*.cjs passed 31. Django check, migration drift and git diff --check passed. Five unrelated line-length findings remain in catalog/admin.py, tests/test_admin_visual.py and tests/test_banners.py.

Chrome LiveServer QA on an isolated test database passed five scenarios covering navigation, search, cart and checkout review, admin filtering, creating bundles and saving settings. Order placement, concurrency, cancellation, allocation and historical snapshots were exercised by Django tests. No production changes or real order submissions. Returns and refunds remain deferred. Additional coupon stacking has no provider. QA used Chrome locally, not a cross-browser device lab.

Connected local pg_retail_dev had no deals and the feature was off. Applied the sole pending catalog migration 0030 for restocking, with no remaining migrations. Enabled the feature, set the featured deal to Chai & Biscuits and copied the existing Tea Time Treats artwork for the vertical banner linking to that deal. Nine demo- slugs, 19 components and 19 gallery photos. Existing product prices, inventory, movement and order counts were unchanged by seeding. To hide samples, disable deals in Settings. The previously empty featured selection, banner and destination can be cleared independently.

|Demo|Placement|QA purpose|
|---|---|---|
|Chai & Biscuits|Featured|Fixed price, primary image and gallery|
|Biryani Night|Home|Three SKUs and percentage discount|
|Lunchbox Treats|Home|Fixed discount and multiple units|
|Tikka & Chutney|Home|Fixed price|
|Pantry Staples|Home|Each and 1500 g of rice|
|Home Care Duo|Home|Fixed discount|
|Pasta Party|Home|Requires six pasta packs with five available, sold out by design|
|Coffee Break|Shop only|Active outside the homepage|
|Baby Care Pair|Inactive|Admin only, public URL verified 404|

Live HTTP and Chrome checks against port 8000 confirmed all eight active detail pages and images, seven purchasable prices and matching allocation totals, disabled sold-out card, seven homepage cards and eight Shop cards. Checked layouts at 1440, 1100, 768 and 390 px. Fixed missing detail stylesheet, overlapping Shop imagery, cropped banner and blank quantity input. Verified thumbnail switching and two-bundle cart addition. Added persistent detail gallery, inactive page and pagination regression coverage in tests/test_deals.py. Browser harnesses are local QA utilities outside the repository.
