# Dynamic Banner Management

**Status** · BANNER-01 through BANNER-07 implemented on `feature/banner-management`.
Independent QA remains deferred. The audit used `development` at `3129227`
(merged PR #76) as its storefront layout reference.
[Implementation backlog](tickets/BANNER-01-08.md).

The review covers the approved routes and their included templates, not the unused
pages embedded in the archived theme. The proposal leaves the storefront's section
order, slot sizes and responsive layout under code control. It adds central
image-based promotion management through the retailer's existing Django admin.
Migration `catalog.0019_banner_management` adds the banner table. In an environment
running this branch, apply forward migrations before opening the storefront.

## 1. Placement inventory

The key names are proposed stable identifiers. Artwork dimensions below are the
current source dimensions or reference sizes, used as initial upload guidance.
They do not describe fixed viewport pixels. Implementation must measure the
actual responsive containers and preserve their CSS constraints and slot counts.

| Group key | Placement and current behavior | Source and geometry |
| --- | --- | --- |
| `home.hero.carousel` | Main hero. Up to three live catalog photos selected in `home02`, each linking to its category in Shop. Existing Swiper provides controls and reduced-motion behavior. | `hero.html` and `dynamic/hero-slider.html`. Reference 810 × 520. Desktop height 522 px, smaller screens use `clamp(280px, 56vw, 440px)`. |
| `home.hero.side.top`, `home.hero.side.bottom` | Two independent static positions beside the hero. Current content is selected catalog photos linking to Shop categories. | `dynamic/hero-promos.html`. Each 360 × 249 reference, hidden through 1024 px. |
| `home.featured.sidebar` | Tall artwork beside Featured Products and above the Best Selling list. A separate Shop Now link opens unfiltered Shop. | `featured-and-sidebar.html`, `ads_12.jpg`, 310 × 480 source, 462 px frame. |
| `home.featured.strip` | Linked artwork below Featured Products and before Trending Products. On phones the desktop fallback shows the full image without cropping. | `featured-and-sidebar.html`, 1530 × 183 desktop and 900 × 300 mobile. |
| `home.promotions.left`, `home.promotions.center`, `home.promotions.right` | Three independently configurable slots between Deal of the Week and On Sale Products. The row appears when at least one slot has an eligible banner. | `promotions.html`. Each slot uses the existing 494 × 250 artwork ratio and responsive stacking order. |
| `home.weekly.left`, `home.weekly.right` | Artwork on either side of Deal of the Week. Both images stood alone before this work. | `weekly-deals.html`, `ads_8.jpg` and `ads_9.jpg`. Each 266 × 489 reference. The existing frames are 535 px on wider screens and 489 px on mobile. |
| `home.presale.strip` | Independent horizontal artwork immediately before On Sale Products. The strip appears when it has an eligible banner. | `section-spacing.html`, 1530 × 183. It follows any promotional row and precedes the progressively loaded category feed. |
| `home.category.rail` + root category PK | One artwork rail for each rendered group of up to two consecutive category sections. JavaScript builds each group as the sections arrive. The original CSS alternated two static background images by group parity. | `content.html`, `snapshot.js`, `snapshot.css` desktop category group. Rail hidden through 1024 px. Source artwork used 266 × 489 or 310 × 480 within the same responsive column. |

That is **11 fixed image placements**, including one carousel group, plus the
existing repeated rail. No separate image slot exists above or between individual
dynamic category sections. The strip above On Sale is the fixed placement in the
inventory. Product cards, category photos, sale badges and list rows convey
catalog data. The Shop `entry-banner` is a breadcrumb container. Product detail
and checkout provide product/media galleries, summaries and navigation. None has
an additional image promotion slot.

### Adjacent storefront content

- The homepage marquee is captured text about USD subscriptions and has inert
  links. It is not an image slot today. The footer shared by home, product and
  checkout, and the separate Shop footer, display an app-download discount
  placeholder. The images are app-store badges. Footer brand logos are
  decorative. The implementation clears the demo promotion in both existing
  locations and preserves their containers.
- Weekly Discount in the header is a text navigation link to Deal of the Week.
  The weekly countdown and captured product cards are separate from its two
  image placements. Preserve the anchor. The broken demo card checkout flow and
  demo countdown are separate storefront defects and should not be mistaken for
  banner scheduling or changed by a banner activation.

## 2. Codebase and reuse

| Area | Baseline at `3129227` | Implementation consequence |
| --- | --- | --- |
| Storefront | `config/urls.py` routes `/` to `home02`. The category route `/home/categories/<pk>/` returns server-rendered fragments. The `/shop/` route serves the existing Django Shop. The archived Home 01 template is not the public home. | Resolve fixed groups in the homepage view. Use the current fragment response for lazy rail content. No new public JSON or per-slot requests. |
| Category hierarchy | `Category.parent`, `position, name, pk` order, `storefront_categories()` traverses reachable active roots and descendants. Home emits ordered root URLs only for populated sections on the unfiltered homepage. Fragment GET verifies root reachability and returns 404 for invalid roots, 204 for empty sections. | Keep the existing section ordering and eligibility. Derive potential rail groups from eligible top-level category records by PK. Keep associations across renames, position changes and reversible hiding. |
| Products and prices | `Product` references `Category` and optional independent `Brand`. A product is public when active, with an active variant and reachable category. `ProductVariant` owns SKU, prices, sale flag, photos and inventory via balance. The durable SKU registry is separate. `display_variant` and `with_selling_price()` use existing active variant ordering. | Target product PKs, not SKUs. Shop price ranges and sale use the same displayed variant annotations as today. Standard Shop may show out-of-stock products and provides a separate stock filter. Do not borrow the stricter Similar Products stock rule. |
| Shop | `ShopFilterForm` and `shop_views.shop` support category (including compatible name URLs and subtree expansion), query name/SKU, unit, min/max price, sale, stock, sort and view. Filter form errors return an empty list. Pagination is 25 products and carries GET parameters. | Add independent subcategory, brand and product selections. Pull reusable predicates out of the current Shop filtering path only where shared with banner eligibility. Keep filter chips/controls in the existing page and drawer. |
| Admin and authorization | `RetailAdminSite`, Catalog sidebar, Brand tables/forms, per-action model permissions through `RoleBackend`, `AttributedModel` and audit middleware. Roles opt in to supported catalog permissions. | Register one Banners module with list, placement view and one edit form. Gate form, target searches, preview files and lifecycle actions on server permissions and safe methods. No default role grants. |
| Media and cache | Existing JPEG/PNG/WebP decoding and 8 MiB upload limits, UUID-style storage paths, category image position/zoom preview, guarded `FileResponse` views, existing `MEDIA_ROOT`, and commit-time media cleanup. Django uses aware timestamps and the configured timezone, currently UTC. No suitable homepage/category data cache is configured. | Reuse validation, storage, admin preview patterns and local timezone. Evaluate current state during ordinary requests. No new storage, caching services, job runner or database. |

## 3. Technical design

### Model and lifecycle

Use one `catalog.Banner` model on the existing database, using
`AttributedModel` for timestamps and actor history. Define a fixed placement
registry in code with a key, label, static/carousel type, surface and responsive
frame geometry. In the admin, a **banner group** is the logical pair of placement
key and category ID (null for fixed placements). No independently editable group
table is needed. Derive dynamic groups from eligible roots at read time, so new
roots appear automatically and admins cannot add unsupported slots. An eligible
root without products may be configured in advance. Its public fragment becomes
available once it qualifies for the existing feed.

| Fields | Rules |
| --- | --- |
| Internal name, placement key, nullable placement category FK | Supported key and valid association required when adding/moving. Fixed placements have no category. Dynamic placements require a supported root. Use `SET_NULL` on deleted placement categories, retaining a clearly detached admin record that cannot render. A hidden or reparented root is dormant. |
| Desktop image, optional mobile image, alt text, two crop settings | Required desktop file, accessible descriptive alt text, optional mobile file. Independent normalized x/y and zoom settings, validated for the selected frame. On a different-aspect placement move, confirm its previews and validate the new crop before saving. |
| Target mode, ordered/canonical ID lists, discount flag, min/max PKR | Persist bounded, deduplicated lists of category, subcategory, brand and product PKs using structured fields rather than a saved URL. Decimal endpoints use the current Shop precision. Retain invalid/deleted selections as detectable references, so an emptied relation never silently widens results. |
| Publication mode, active flag, nullable start/end, archive marker | Manual ignores scheduling fields and follows active state. Scheduled windows are start-inclusive and end-exclusive when set. Neither mode displays inactive/archived rows. Validate consistent aware timestamps and end after start. Expiry is derived, not a write. |
| Priority, display order, default designation | Nonnegative values. Static selects highest priority, then PK ascending. Carousel sorts display order ascending, then PK. Use conditional unique constraints to enforce one default per fixed group or associated rail. Report conflicts clearly and handle races. |

Use indexes that match registry key/category and the active, unarchived
candidate query. Add time-related indexes only if query plans justify them.
Default resolution occurs after validating state and targeting. A static group
tries candidates by priority and then its eligible default. A carousel uses all
eligible slides in display order, including an eligible default. If neither path
returns art, retain the frame without an anchor or placeholder artwork. A
carousel still occupies one layout slot even when its slide count changes.

Save the image reference, crop, targeting and publication criteria in one DB
transaction. Transaction-protect conflicting edits with the existing admin row
locking pattern. Deactivation changes visibility immediately. Archive preserves
configuration, and restore returns an inactive banner. Duplicate creates an
independent inactive, non-default record. Delete is a confirmed, permission-checked
POST. Image keys are immutable and generated in the existing storage. Duplicates
can share a stored original. Delete superseded files after commit only after
checking that no desktop/mobile field still references them. Serialize duplicate
and replace/delete on the source record. Failed saves must preserve the old
references and clean up newly uploaded, unattached files.

### Targeting and Shop

- Use canonical repeated parameters `category`, `subcategory`, `brand` and
  `product`, plus existing `sale=sale`, `min_price` and `max_price`.
  Generate links using the Shop route name and encoded stable IDs. Support
  old category name links. A valid canonical ID takes precedence over a numeric
  name collision. The existing category field continues to accept a reachable
  leaf ID for backward compatibility.
- Union selected values inside each type, expand selected category/subcategory
  nodes through the existing hierarchy, then intersect different types. Make the
  subcategory constraint separate from category, so a mismatched parent and
  subcategory return an empty list. Category picker offers roots (including
  standalone categories). The subcategory picker offers reachable nonroots. Exact
  products use public product IDs. Existing valid links and selection behavior
  for price, sale, stock, selling unit and sort stay supported.
- A new dynamic banner preselects its placement root as targeting. Save targeting
  independently, including a deliberate override. All Products clears every
  configured criterion and links to plain `/shop/`. Filtered mode requires at
  least one criterion. Reject unknown IDs and invalid ranges. A previously saved
  reference which is deleted or no longer selectable must not quietly become
  unfiltered. Keep existing Brand behavior where deactivation does not hide
  products. The admin picker offers active brands for new selections and
  retains saved references to existing inactive brands.
- Show the applied filters in both desktop and mobile Shop, including selected
  children, brands and products. Each removable filter link removes only itself
  and resets page. Clear all restores the unfiltered catalog. Preserve other
  parameters during applying filters, stripping pagination when criteria change.
  Preserve them through sorting, pagination, refresh, history and shared URLs.

### Admin and media

Use a permission-aware Catalog/Banners sidebar entry, paginated search/filter
list and a placement view using the site's catalog tables. Expose the thumbnail,
name, slot, associated category, summary, publication mode and computed status,
dates, priority/order, default and available actions. Differentiate draft/inactive,
upcoming, expired, archived, detached and active promotions with no qualifying
products. Keep status and filter evaluation read-only and bounded to the current
admin page. Use paginated searchable existing catalog selectors rather than
rendering all products. Enforce the relevant banner and catalog view permissions
on lookup and delivery, and change/add/delete as appropriate on every action.

Reuse the category photo preview's safe object-URL handling and its
position/zoom controls. Give administrators two fixed frames and show recommended
dimensions by placement. Auto-fit on upload and allow x/y, zoom, confirm and cancel
for each. Keep an image once, with crop settings and proportional CSS framing in
the preview and in the public renderer. Validate image decode, pixel limits,
size, content type and crop bounds server-side. Use fixed frames, keyboard-accessible
controls, and a breakpoint-aware `picture` that falls back to desktop art when
no mobile image is supplied. A desktop-only placement stays desktop-only. The
entire public image is an accessible link. Configured alt text is the accessible
name. The image itself contains the promotional copy.

Follow the guarded photo-serving pattern for staff previews and public images.
Public image routes serve validated raster bytes with `nosniff` and no admin
metadata. Reject requests for inactive, archived, out-of-window or detached
records. Product existence controls HTML inclusion. Use versioned media references
to keep the image, crop and Shop link consistent for each HTML response. If a
file has been replaced, its previous URL must never serve the new version.
Keep staff preview URLs and unpublished asset names out of public HTML.

### Retrieval, progressive loading and cost

Use the existing public category data and the same reusable Shop query filters.
Fetch all fixed-group candidates in one query. On a normal category GET, fetch
only the relevant rail candidate group and return the rail markup in the existing
fragment alongside that section. Preserve the first-element section contract,
carousel initialization, loading/retry states, 204/404 behavior, and isolation
from the initial homepage query. No unrelated category groups are fetched.
Under proposed first-root rail ownership, carry the eligible fragment's rail
markup into the pair's current rail when JavaScript opens a group. Skip stale
categories exactly as now so the next rendered root becomes the lead. A section
which is the second in a pair does not replace the lead's chosen artwork.

Validate candidate target references in bulk. Reuse loaded reachable categories
and fetch only referenced brands and products. Canonicalize distinct targeting
specifications and reuse results within the request. Resolve each static group's
highest-priority promotion or default after evaluating its eligible candidates.
Use SQL `Exists` expressions from the shared Shop filters in bounded batches of
distinct specs. A batch can annotate a one-row candidate queryset with these
expressions, returning booleans without materializing matching products or exact
counts. Carousel results reuse the same batch and preserve display order. Use
already-known visibility evidence for All Products when it is sufficient.
Batch ORM work across banners and account for database work per distinct
target. Avoid global result caching while publication and product
eligibility depend on current data.

Public contracts are an extended existing Shop GET, the same homepage and
category fragment endpoints, and narrow read-only banner image delivery. No
publication jobs, polling, analytics, tracking redirects, schema changes to
pricing/inventory, or new infrastructure.

## 4. Validation and rollout

Read-only baseline on the existing isolated PostgreSQL QA database at
`3129227` with 62 visible products and 18 active roots. The measurements include
the transaction wrapper used for a read-only Django test-client request. Only
HTML responses are counted here, with no browser image requests.

| Route | HTTP | DB statements observed | Response bytes |
| --- | ---: | ---: | ---: |
| `/` | 200 | 12 | 249,825 |
| `/shop/` | 200 | 6 | 120,900 |
| `/home/categories/19/` | 200 | 4 | 11,680 |

Developer validation at `6c8eb32` used isolated PostgreSQL and synthetic media.
All 352 repository Django tests, 29 JavaScript tests and one additional
Chromium smoke test passed. The browser check covered responsive art and
filtered Shop navigation at 390, 768 and 1440 px, the desktop category rail,
and separate desktop and mobile crop controls in admin. The query regression
resolved 20 slides sharing a target in two statements after category data
was loaded. Ruff lint and format checks for changed Python files and the
migration drift check passed. The repository-wide format check still flags
the existing catalog migration 0011.

For independent QA, repeat the same fixtures and compare measurements on the
candidate SHA. Add fixed and lazy candidates with duplicate and distinct targets, empty
placements, and scheduled and expired rows. Record query counts, elapsed
times, response size, browser request counts and representative PostgreSQL
plans. Verify that unrelated rail groups do not affect an initial request and
that queries do not grow by one per banner. Include full viewport and keyboard
QA at approximately 390, 768 and 1440 px, desktop rail pairing, responsive image
selection, cross-request edits, expired promotions, real Shop filtering and
cart/checkout regression. Use the existing separate QA database and media.

Use forward migrations only. Start with empty groups behind existing layout
frames, with staff-supplied artwork and no hardcoded data migration for the
current examples. The release handoff should inventory and populate desired
slots in admin before rollout if the retailer wants them filled from day one.
Empty groups are a supported state.

## 5. Placement decisions

1. **Owner of a shared category rail.** Keep one physical rail per current
   pair and use the first displayed category as owner, keyed by its stable ID.
   This preserves layout and stored settings across reordering. A category
   which moves to second keeps its settings and sits beside the lead category's
   banner. This is the ownership rule used when implementation was authorized.
2. **Demo text surfaces.** Clear the marquee subscription copy and footer app
   discount placeholders while preserving their layout containers. Header
   navigation and footer logos continue to serve their existing roles.
