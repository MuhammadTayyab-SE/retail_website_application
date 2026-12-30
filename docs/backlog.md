# Project backlog

## Weight-based products and inventory

[WINV-01–WINV-09](weight-inventory-plan.md) are in Backlog pending plan approval.
The proposed sequence is **01 → 02 → 03 → 05 → 04 → 06 → 07 → 08 → 09** with
one focused PR per ticket. The plan records the migration, discount and
cancellation decisions that gate implementation.

## Similar Products phase 1

- [SIM-01 / #71](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/71) — In Development. Select recommendations and expose a read-only product detail endpoint. Depends on the variant inventory and visibility implementation in local development.
- [SIM-02 / #72](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/72) — Backlog. Load recommendations below product details and reuse the Shop cards. Depends on SIM-01.
- [SIM-03 / #73](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/73) — Backlog. Independently verify selection, browser behavior and product detail regressions. Depends on SIM-01 and SIM-02.

See [the Similar Products tickets](tickets/SIM-01-03.md) for acceptance criteria and release dependencies.

## Catalog/inventory MVP strategy - 2026-11-04

Reviewed baseline: development **88c7536**, with planning PR #65 and completed
Brand/SKU PRs #66/#67 merged. See [the current plan](catalog-inventory-plan.md)
for actual implementation/test coverage, schema gaps, four-tab UI, ownership of
remaining work and integration tests. Historical entries below are not current
GitHub status evidence.

Disposable development/test catalog and transaction data need not be preserved.
No legacy backfill/mapping engine is required. This is not permission to delete
data: confirm the isolated target and exact scope and obtain explicit approval
before any destructive DB/schema/data action. Never reset shared/staging/production
databases or remove unrelated data/code/completed functionality. Preserve the
migration chain with forward changes. No feature or QA run starts in this review.

### Current CINV issues and dependencies

| Increment | Issue | State | Dependencies |
|---|---|---|---|
| CINV-01: Brand management and optional product association | [#54](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/54) | Done | development f0567ea; historical #6/#7 closed |
| CINV-02: Durable SKU issuance and pre-order correction history | [#55](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/55) | Done | development f0567ea; historical #6/#7 closed |
| CINV-03: Variant identity, automatic defaults and variant photo ownership | [#56](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/56) | In Development | CINV-01, CINV-02 |
| CINV-04: Canonical variant cost, regular and sale pricing | [#57](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/57) | Backlog | CINV-03 |
| CINV-05: Variant inventory balance and immutable movement foundation | [#58](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/58) | Backlog | CINV-03 |
| CINV-06: New opening stock and single-writer checkout inventory integration | [#59](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/59) | Backlog | CINV-04, CINV-05 |
| CINV-07: Stock overview, recorded adjustments and stock history | [#60](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/60) | Backlog | CINV-06 |
| CINV-08: Exact variant quantities across cart, checkout and order outputs | [#61](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/61) | Backlog | CINV-04, CINV-06 |
| CINV-09: Four-tab product workflow with per-variant galleries | [#62](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/62) | Backlog | CINV-01, CINV-03, CINV-04, CINV-06, CINV-07, CINV-08 |
| CINV-10: Finish Catalog/Inventory navigation and module-scoped rendering | [#63](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/63) | Backlog | CINV-01, CINV-07, CINV-09 |
| CINV-11: Independent clean-install and catalog/inventory integration QA | [#64](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/64) | Backlog | CINV-01, CINV-02, CINV-03, CINV-04, CINV-05, CINV-06, CINV-07, CINV-08, CINV-09, CINV-10 |

Recommended one-ticket order: **03 -> 04 -> 05 -> 06 -> 07 -> 08 -> 09 -> 10 -> 11**.
CINV-03 was started by the user on 2026-11-05; database execution/testing await
explicit isolated-target approval. Future destructive operations still have separate
target/approval gates. CINV-01/02 are Done by merge, with fresh integration QA still
required. Reuse their code and the current gallery/checkout/admin, not new copies.
Exactly four product tabs: **Basic Info, Variants, Photos, Availability**.
Variant-image schema/operations belong to #56; tab composition to #62; pricing to
#57; ledger operations to #58/59 and stock views to #60. No duplicate responsibilities.

GitHub issue links remain in docs/github-issues.json. PM -> Developer -> QA -> My
Review uses one active implementation, isolated branch/draft PR and exact-SHA
evidence. QA execution follows an authorized handoff/environment; prior hold is
not silently lifted. Merge/deployment still require explicit approval.

## SETUP-001 - Establish team and project baseline
- Priority: P0. State: Done (merged PR16). Owner: Developer subagent. Reviewer: PM / Technical Lead. Validator: QA subagent.
- Scope: documentation and repository hygiene only; no application implementation.
- Acceptance: required documents exist; deployment isolation and shared source are explicit; unresolved decisions are recorded; prioritized tickets have acceptance criteria and dependencies; PM and independent QA review are recorded; no secrets or existing work are overwritten.
- Dependencies: none.
- Validation: document and diff review; no application tests exist. PR/merge require verified GitHub access and user merge approval.

## MVP tickets

MVP-001 is merged (PR #19). User removed MVP-002 and authorized MVP-003 then MVP-004 on 2026-10-10. Developer owns both in isolated branch `feature/mvp-003-004-admin-categories`. Implementation exists; both are Blocked for required PostgreSQL validation and GitHub publication. See docs/tickets/MVP-003-004.md. Other tickets remain Backlog. GitHub is not authenticated in this session; these are local statuses, not claims of remote transitions.

### MVP-001 - Django/PostgreSQL foundation (merged PR #19)
- Priority: P0. Dependencies: SETUP-001 merged (Done); D-001 adopted. Current scope is local development/testing; production hosting is deferred.
- Acceptance: Django project and dependency lock exist; development and automated-test configuration uses PostgreSQL; configuration comes from environment; startup fails clearly for missing required settings; example environment contains placeholders only; health endpoint exposes no secrets; clean-install and test commands are documented and actually run; no storefront feature is included.

### MVP-002 - Isolated local retailer configuration (Removed)
- Removed by user on 2026-10-10; retained here for historical traceability only.

### MVP-003 - Super Admin, worker roles, module permissions and audit logs
- Priority: P0. State: In Development. Owner: Developer role. User authorized expanded implementation on 2026-10-11; supersedes D-004's single-admin-only restriction.
- Dependencies: MVP-001; integration with MVP-004; Product attribution integrates when MVP-005 introduces Product persistence.
- Acceptance: Super Admin manages worker accounts and roles; server-enforced module/action permissions apply immediately to existing sessions; workers cannot administer accounts/roles/audit logs; password reset without password disclosure; immutable portal audit history; creator/editor and timestamps on Parent Categories and Categories, with reusable Product foundation. Independent QA required before user review.
- Evidence and remaining scope: docs/tickets/MVP-003-roles-audit.md. GitHub #4 is the authoritative expanded requirement.

### MVP-004 - Dynamic categories
- Priority: P0. Dependencies: MVP-003; category decisions confirmed 2026-10-10. Parent/subcategories; deactivate only, permanent deletion disabled. Remaining D-005 product rules affect MVP-005.
- Acceptance: authorized staff can create, edit, order and deactivate categories; storefront reads active categories from database; duplicate/invalid values receive useful errors; product-associated deletion behavior is defined and tested; empty catalog renders safely.

### MVP-005 - Products, variants and images
- Status: In Development; developer implementation complete, independent QA pending.
- Priority: P0. Dependencies: MVP-004 (merged); product choices confirmed 2026-10-11.
- Agreed: flexible text attributes; required store-wide unique normalized SKUs; permanent confirmed deletion; JPEG/PNG/WebP up to 8 MB. See docs/tickets/MVP-005.md.
- Acceptance: staff manage products and agreed variant attributes/SKUs; products belong to database categories; active/inactive visibility is enforced; validated image uploads use configured storage; invalid uploads fail safely; variant identifiers are unique within the retailer; product and variant edit permissions are tested.

### MVP-006 - Variant prices and stock
- Priority: P0. Dependencies: MVP-005; D-007 country/tax/rounding (currency PKR agreed), D-008 stock rules.
- Acceptance: authorized staff edit decimal prices and agreed stock quantities per variant; invalid/negative inputs are rejected as agreed; customer view uses database prices; unavailable variants cannot be ordered; concurrent purchase tests prevent overselling under agreed reservation rules; price and stock changes have agreed audit evidence.

### MVP-007 - Responsive browse, search and product detail
- Priority: P0. Dependencies: MVP-004-006; D-009 visual direction approved.
- Acceptance: mobile and desktop layouts expose database categories, products, variants, current prices and availability; search/filter behavior is agreed and tested; empty/error states are usable; keyboard navigation and image descriptions work; browser evidence records viewport, browser and commit. Zilly is inspiration only; do not copy licensed assets.

### MVP-008 - Cart and server-side totals
- Priority: P0. Dependencies: MVP-006-007; D-007, D-010 cart/identity.
- Acceptance: customers add/update/remove agreed variants; quantities are validated; totals are calculated server-side using current authoritative prices; stale price and stock changes are explained; cart persistence follows agreed guest/account rules; tampered totals cannot affect order values.

### MVP-009 - Branding and homepage banners
- Priority: P1. Dependencies: MVP-003, MVP-007; D-009.
- Acceptance: staff configure retailer name, logo, agreed colors/contact fields and ordered active banners; configured branding appears responsively; invalid images/links are rejected; inactive banners are hidden; missing configuration has safe defaults.

Dynamic Banner Management details the banner portion of MVP-009. Retailer
branding remains under MVP-009. The [design](banner-management-plan.md) and
BANNER-01 through BANNER-07 are on `feature/banner-management`, queued for
independent QA. All eight tickets are P1. BANNER-08 is in Backlog while QA is paused.

| Ticket | Scope | Dependencies |
| --- | --- | --- |
| [BANNER-01](tickets/BANNER-01-08.md#banner-01--shop-targeting-and-filter-state) | Shop targeting and filter state | MVP-007, public catalog and design approval |
| [BANNER-02](tickets/BANNER-01-08.md#banner-02--placement-registry-banner-model-and-lifecycle) | Placement registry, banner model and lifecycle | Existing category lifecycle and media, design approval |
| [BANNER-03](tickets/BANNER-01-08.md#banner-03--central-banners-admin-and-placement-view) | Central Banners admin and placement view | BANNER-01, BANNER-02 |
| [BANNER-04](tickets/BANNER-01-08.md#banner-04--image-uploads-previews-and-crop-adjustment) | Image uploads, previews and crop adjustment | BANNER-02, BANNER-03 |
| [BANNER-05](tickets/BANNER-01-08.md#banner-05--request-time-publication-and-product-eligibility) | Request-time publication and product eligibility | BANNER-01, BANNER-02 |
| [BANNER-06](tickets/BANNER-01-08.md#banner-06--fixed-storefront-placements) | Fixed storefront placements | BANNER-04, BANNER-05, demo content decision |
| [BANNER-07](tickets/BANNER-01-08.md#banner-07--dynamic-category-rail-integration) | Dynamic category rail integration | BANNER-05, BANNER-06, rail ownership decision |
| [BANNER-08](tickets/BANNER-01-08.md#banner-08--independent-qa-and-release-evidence) | Independent QA and release evidence | BANNER-01 through BANNER-07, independent PM review |

### MVP-010 - Delivery settings and checkout eligibility
- Priority: P0. Dependencies: MVP-003, MVP-008; D-011 delivery model.
- Acceptance: staff configure agreed zones, charges, minimums and availability; checkout validates address/zone and delivery eligibility server-side; out-of-zone, closed-window and threshold failures are clear; fee boundaries are tested; customers see final delivery cost before submitting.

### MVP-011 - Order placement and payment method
- Priority: P0. Dependencies: MVP-008, MVP-010; D-010, D-012 payment, D-013 order lifecycle.
- Acceptance: agreed checkout fields validate; order stores immutable item/price/address snapshots; stock update and order creation are atomic; repeated submissions cannot create duplicate orders; payment behavior matches the approved MVP method; failures leave consistent stock/order state; confirmation reveals only authorized order data.

### MVP-012 - Admin order processing
- Priority: P0. Dependencies: MVP-003, MVP-011; D-013.
- Acceptance: authorized staff list/filter orders and inspect snapshots; only agreed status transitions are permitted; cancellation/restocking behavior follows the decision; customer information access is restricted; transitions and concurrent edits have tested behavior and agreed audit history.

### MVP-013 - Customer order access and notifications
- Priority: P1. Dependencies: MVP-011-012; D-010, D-014 notifications/privacy.
- Acceptance: customers access only their authorized orders using the agreed mechanism; agreed notifications fire once for relevant events; provider failures do not corrupt orders; messages disclose no unrelated customer data; retention rules are documented.

### MVP-014 - Local release validation and deferred production readiness
- Priority: P0. Dependencies: all approved local MVP scope; D-014 and D-015 local validation needs.
- Acceptance: independent QA runs agreed positive/negative/permission/concurrency and mobile/desktop regression on exact release SHA with synthetic data; local clean-install/startup, configuration and isolated database/media checks are recorded; unavailable local checks and unresolved bugs are explicitly dispositioned by PM/user; production hosting, HTTPS, monitoring, backup retention/recovery and rollout validation are deferred to a future production-readiness ticket; production deployment remains gated on explicit user approval.

## Customer Account Management

### [STOREFRONT-01](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/109) — Shared masthead and utility bar

- Match the prototype logo, search, utility bar and navigation. Show the live cart subtotal in the header, with both cart controls opening the existing drawer.
- Verify desktop, tablet and mobile mastheads across the homepage, catalog and account/checkout layouts.

### [STOREFRONT-02](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/110) — Shared product cards

- Depends on STOREFRONT-01. Use the supplied storyboard card layout across product collections, including recommendations and filtered shop pages.
- Use larger product photos on white backgrounds. Preserve promotional banners, Trending, Best Selling, Top Rated, variant URLs, stock states and existing cart pricing.

### [STOREFRONT-03](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/111) — Wishlist on the storefront

- Depends on STOREFRONT-02 and ACCOUNT-09. Save as a guest, merge into the private account wishlist on login, and synchronize all hearts and header counts.
- Verify duplicate protection, out-of-stock saves, removal, and add-to-cart from the dedicated wishlist.

See the [discovery report and acceptance criteria](features/customer-accounts.md).

| Ticket | Title | State | Dependencies |
| --- | --- | --- | --- |
| [ACCOUNT-01](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/93) | Add the customer identity foundation and admin directory | In QA | Discovery |
| [ACCOUNT-02](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/94) | Configure customer authentication and verified email flows | In QA | [ACCOUNT-01](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/93) |
| [ACCOUNT-03](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/95) | Add Google sign-in and secure account linking | In QA | [ACCOUNT-02](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/94) |
| [ACCOUNT-04](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/96) | Checkout phone ownership verification | Superseded by ACCOUNT-PHONE-01 and ACCOUNT-PHONE-02 | ACCOUNT-02 |
| [ACCOUNT-05](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/97) | Build account navigation, dashboard, profile and addresses | In QA | ACCOUNT-02, ACCOUNT-04 |
| [ACCOUNT-06](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/98) | Add customer order history, timeline and receipts | In QA | [ACCOUNT-05](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/97) |
| [ACCOUNT-07](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/99) | Add verified guest tracking and previous-order claims | In QA | ACCOUNT-04, ACCOUNT-06 |
| [ACCOUNT-08](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/100) | Add owned carts and Buy Again | In QA | [ACCOUNT-06](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/98) |
| [ACCOUNT-09](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/101) | Add wishlist and named shopping lists | In QA | [ACCOUNT-08](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/100) |
| [ACCOUNT-10](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/102) | Integrate eligible customer returns and refunds | Blocked | ACCOUNT-06, ACCOUNT-07 |
| [ACCOUNT-11](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/103) | Add verified-purchase product reviews and moderation | Backlog | ACCOUNT-06, ACCOUNT-07, ACCOUNT-10 |
| [ACCOUNT-12](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/104) | Add order notifications and channel administration | Backlog | ACCOUNT-06, ACCOUNT-07, ACCOUNT-10 |
| [ACCOUNT-13](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/105) | Add account deletion requests and customer support actions | Backlog | ACCOUNT-05, ACCOUNT-06, ACCOUNT-10 |
| [ACCOUNT-14](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/106) | Run independent customer account QA and document rollout | Backlog | ACCOUNT-03, ACCOUNT-04, ACCOUNT-07, ACCOUNT-09, ACCOUNT-10, ACCOUNT-11, ACCOUNT-12, ACCOUNT-13 |

### Storefront navigation and contact phone revisions

| Ticket | State | Dependencies | Acceptance criteria |
| --- | --- | --- | --- |
| ACCOUNT-NAV-01 | In Development | ACCOUNT-05, ACCOUNT-09 | Hamburger always opens storefront navigation. The verified customer's profile opens the same account links as the desktop sidebar. Mobile drawers support keyboard dismissal, outside dismissal and independent scrolling. Account pages retain the header cart and hide the floating cart. Returns, reviews and notifications require ACCOUNT-10, ACCOUNT-11 and ACCOUNT-12 respectively. |
| ACCOUNT-PHONE-01 | In Development | ACCOUNT-02 | Customer authentication settings expose a retailer-local default phone country, initially Pakistan. A shared field uses maintained country metadata, preserves existing international values and stores valid submissions in E.164 format. |
| ACCOUNT-PHONE-02 | In Development | ACCOUNT-PHONE-01, ACCOUNT-03, ACCOUNT-07 | Registration, profile, address, admin and checkout reuse the field. Phone ownership verification is retired from customer routes and admin settings. Guest order claims rely on the verified order contact email and the existing time-limited confirmation link. |

## Bug ticket template

ID / linked feature and PR; severity and priority; state; responsible developer role; exact commit SHA; OS/browser/viewport and test database context; prerequisites; numbered reproduction steps; expected result; actual result; evidence; PM routing decision; fix commit; retest and regression evidence. QA reports defects and never silently changes application code.


## GitHub Issues

| Ticket | Issue |
|---|---|
| SETUP-001 | [#1](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/1) |
| MVP-001 | [#2](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/2) |
| MVP-002 | [#3](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/3) |
| MVP-003 | [#4](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/4) |
| MVP-004 | [#5](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/5) |
| MVP-005 | [#6](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/6) |
| MVP-006 | [#7](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/7) |
| MVP-007 | [#8](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/8) |
| MVP-008 | [#9](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/9) |
| MVP-009 | [#10](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/10) |
| MVP-010 | [#11](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/11) |
| MVP-011 | [#12](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/12) |
| MVP-012 | [#13](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/13) |
| MVP-013 | [#14](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/14) |
| MVP-014 | [#15](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/15) |

## ADMIN-UI-001 ? Consistent Zilly-inspired administration

- Issue: [#22](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/22).
- Priority P1. State: In Development; visual revision requested, QA deferred by user.
- Owner: Developer. Reviewer: PM. Validator: independent QA agent.
- User authorized full admin styling after the login-only PR #21. MVP-003/004
  and login PR #21 are merged; earlier blocked-state entries above are historical.
- Scope: dashboard, shared navigation, app overview, categories list/search/filter/
  inline edits, add/edit/history, password change and logout; coherent Zilly-inspired
  green/sage/yellow/white palette, original assets, responsive layout and focus/errors.
- Preserve owner-only access, CSRF, POST logout, category validation/deactivation and
  deletion restrictions. Dashboard counts must come from database; no fake commerce data.
- QA records linked defects, severity, exact SHA, evidence, developer fix and retest;
  desktop/tablet/mobile screenshots are required for visual acceptance. Browser
  unavailability blocks visual signoff, not functional implementation.
- Developer fixed QA-ADMIN-001 shared-shell gap and QA-ADMIN-002 login fallback;
  31 PostgreSQL tests passed. Independent QA results and remaining visual checks are
  recorded in docs/tickets/ADMIN-UI-001.md and the linked PR. Done still requires merge.

- 2026-10-10 visual revision: Developer is refining the existing admin-visual branch/PR #25 in place. Strong green/yellow shell, readable type, dashboard, login, tables and forms are updated first. Prior test evidence covers the earlier candidate only; renewed QA will follow user visual review.

- Latest visual direction: user-supplied `supporting docs/POS-Standalone.html`. Same admin-visual branch/PR #25; navy navigation, emerald actions, mint selection, compact category dashboard and cool-gray workspace replace the grocery promotional treatment. In Development; QA deferred by user.

ADMIN-UI-001 latest revision: exact-token navy/emerald shell in PR #25; explicit sidebar grid and single navigation. Developer 31-test/static checks and independent PM source review passed. Browser screenshots, interaction/console checks and independent QA remain pending; In Development. See docs/tickets/ADMIN-UI-001.md.

CATALOG-UI-002 ? In Development: category photos, adjustment sidebar, local storage, thumbnail list and existing parent/child hierarchy. Same admin-visual PR #25. QA deferred explicitly by user. CATALOG-FLOW-003 ? Backlog: brand/product management follows category work, as confirmed by user.
