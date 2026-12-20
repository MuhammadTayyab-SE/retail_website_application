# Banner Management development tickets

Parent [MVP-009](../backlog.md#mvp-009---branding-and-homepage-banners). All tickets
are **Backlog**, priority **P1**, pending approval of the
[technical design and placement decisions](../banner-management-plan.md#5-decisions-for-approval).
Dependencies below are logical. Start with BANNER-01 after approval and keep one
implementation ticket active at a time. Use the current `development` and normal
draft PR, independent QA and merge approval workflow.

## BANNER-01 · Shop targeting and filter state

- **Objective and business requirements.** Customers receive the intended Shop
  subset and can change or remove each filter. Support category, subcategory,
  brand, product, current discount and price range, and unfiltered Shop.
- **Technical requirements and implementation scope.** Extend `ShopFilterForm`
  and the existing GET filter UI. Share the necessary catalog predicates with
  later banner eligibility. Preserve legacy category URLs, stock, unit, search,
  sort, pagination and display-price semantics.
- **Dependencies.** MVP-007, merged public category/variant catalog, approved
  design. **Out of scope.** Banner models, alternative catalog queries, changes to
  SKU, price, discounts, inventory or checkout.
- **Acceptance criteria.** Use stable IDs, OR within each selection and AND across
  types including category versus subcategory. Invalid or deleted IDs fail closed.
  Removing or clearing filters is reflected in the UI and shareable URL. Sorting,
  page 2, search and browser navigation retain the intended filter state.
- **Testing.** Django tests for all filter types, category nesting and legacy URL
  resolution, empty and invalid results, multi-value composition, price/discount
  consistency with the display variant and filter preservation across pagination.
  Browser tests cover direct links, filter controls and removal on desktop/mobile.

## BANNER-02 · Placement registry, banner model and lifecycle

- **Objective and business requirements.** Store independent promotions per slot
  with lifecycle, scheduling and fallback configuration. Retain archived and
  expired promotions for reuse.
- **Technical requirements and implementation scope.** Add one attributed model,
  supported registry keys and forward migrations. Enforce field ranges, legal
  associations, date windows and default uniqueness. Implement atomic updates,
  inactive duplicates, archive/restore, permission-aware deletion and safe image
  reference cleanup using the current storage.
- **Dependencies.** Approved design, category lifecycle and existing media.
  **Out of scope.** Rendering, crop editor UI, seed artwork and infrastructure.
- **Acceptance criteria.** Fixed and category placement identities validate.
  Reordering and renaming categories do not update banner configuration. Hidden
  or removed associations cannot publish. Duplicate/restore never publish
  automatically. Two concurrent default assignments cannot succeed for one group.
  Delete/replace and rollback preserve media still referenced by any banner.
- **Testing.** Clean and forward migration tests on isolated PostgreSQL, constraint
  and concurrent-save tests, duplicate/archive/restore/move tests, broken
  associations and shared desktop/mobile file retention and rollback tests.

## BANNER-03 · Central Banners admin and placement view

- **Objective and business requirements.** Staff use one searchable module to
  identify a placement and manage all promotions within it.
- **Technical requirements and implementation scope.** Reuse the Catalog admin
  shell, table, role permission and audit patterns. Provide list and placement
  views, correct columns, filtered and paginated searches, one banner edit form,
  searchable catalog selectors and lifecycle actions. Auto-discover eligible root
  placements and show dormant/detached configuration safely.
- **Dependencies.** BANNER-01 and BANNER-02. **Out of scope.** Branding theme
  configuration, arbitrary layouts, advanced image adjustment and storefront
  rendering.
- **Acceptance criteria.** Authorized staff can create and edit, duplicate,
  activate/deactivate, archive/restore, move and delete with confirmation. The
  assigned placement and target summary are separate. Category-associated
  creation defaults to that category and All Products clears all targets. Staff
  without the relevant permissions cannot access actions or lookup/preview routes.
- **Testing.** Admin form/action/lookup tests for allowed and denied roles, CSRF
  and methods, placement/value validation, category discovery and dashboard/module
  rendering. Browser check of filtering, navigation and mobile admin layout.

## BANNER-04 · Image uploads, previews and crop adjustment

- **Objective and business requirements.** Staff upload artwork and adjust it
  in the actual desktop/mobile frames while slot sizes remain fixed.
- **Technical requirements and implementation scope.** Validate uploads using
  current media rules. Introduce independent, bounded crop controls with
  proportional preview, zoom, position, confirmation and cancellation. Show
  recommended dimensions before upload and require review on incompatible moves.
  Provide the same sizing rules for the public responsive image component.
- **Dependencies.** BANNER-02 and BANNER-03. **Out of scope.** External storage,
  separate promo text, free resizing and image processing on storefront reads.
- **Acceptance criteria.** Missing or corrupt desktop art fails validation.
  Desktop and optional mobile crops preview independently, persist on save and
  restore correctly on cancel. Optional mobile artwork falls back to the desktop
  original. An incompatible move cannot publish until the crop is reviewed.
- **Testing.** Invalid/mislabeled/oversized files, pixel and crop bounds, protected
  preview and revert behavior. Browser preview/read parity, no stretching,
  mobile fallbacks and visual review at supported viewport sizes.

## BANNER-05 · Request-time publication and product eligibility

- **Objective and business requirements.** Serve the eligible promotion for
  each group at the right time, falling back when targets stop matching.
- **Technical requirements and implementation scope.** Implement selection for
  static and carousel modes, schedule/default evaluation, batched product
  existence checks using BANNER-01's shared visibility and filters, valid target
  URL resolution and guarded versioned media delivery. Selection and media reads
  do not modify catalog or publication state.
- **Dependencies.** BANNER-01 and BANNER-02. **Out of scope.** Layout integration,
  promotion analytics, workers, polling and a new cache.
- **Acceptance criteria.** Test time-boundary precedence, manual deactivation,
  highest-priority static selection, carousel display order, deterministic ties,
  default fallback and empty groups. Products becoming ineligible or eligible
  change subsequent responses without saving a banner. No per-banner catalog
  round trip for a group or a request.
- **Testing.** Frozen clock, valid/invalid/deleted targeting, restored matching
  products, out-of-stock parity with Shop, default conflict, media access,
  zero database writes on reads and query-scaling tests on synthetic data.

## BANNER-06 · Fixed storefront placements

- **Objective and business requirements.** Manage all agreed fixed placements
  through the admin while preserving the existing storefront layout.
- **Technical requirements and implementation scope.** Resolve groups in
  homepage SSR. Replace the product-derived art and static demo images in the
  inventory with the shared responsive clickable image component. Keep the hero
  controls, section order, stripe dimensions and independent three-slot row.
  Respect the approved disposition of the demo text surfaces.
- **Dependencies.** BANNER-04, BANNER-05 and approval of the demo content boundary.
  **Out of scope.** New sections, mobile variants of currently desktop-only
  slots, replacing Weekly Deals product cards, or changing actual discounts.
- **Acceptance criteria.** All eleven confirmed fixed images are configurable.
  Each approved slot preserves dimensions and display breakpoints with or without
  art. Clicking the whole image opens filtered Shop. No hardcoded fallback art
  or captured placeholder link is used for these placements.
- **Testing.** SSR targeted selection, carousel with zero/one/multiple/waiting
  slides, per-slot schedule/target isolation, media breakpoint choice, keyboard
  access, fixed geometry and mobile/tablet/desktop visual regression.

## BANNER-07 · Dynamic category rail integration

- **Objective and business requirements.** Keep category-associated promotions
  stable by category ID and load them alongside existing category sections.
- **Technical requirements and implementation scope.** Implement approved
  pair-rail ownership. Attach relevant renderable artwork to the existing
  category fragment and use the current JavaScript group assembly. Preserve
  section order, carousels, loading/retry and blank frame behavior.
- **Dependencies.** BANNER-05, BANNER-06 and approved category rail ownership.
  **Out of scope.** Arbitrary slots above/between categories, a second rail,
  new fetch endpoints, feed-wide preloading or category lifecycle changes.
- **Acceptance criteria.** Joining, reordering or hiding active roots changes
  rendered placement as approved without rewriting stored banner settings or
  targeting. Deleted associations do not leak. Initial homepage does not fetch
  rail data. Each relevant fragment adds only its associated lookup and existing
  product data remains correct.
- **Testing.** Root/child/standalone, hidden/deleted/empty, reorder and rename,
  leading/trailing/odd pair, 204/404 skip/retry, category banner override,
  desktop-only rail layout, no new network requests and fixed-vs-dynamic query
  checks.

## BANNER-08 · Independent QA and release evidence

- **Objective and business requirements.** Verify the end-to-end admin and
  customer flows on the exact review commit with retailer isolation preserved.
- **Technical requirements and implementation scope.** Independent QA uses a
  separate checkout, existing isolated PostgreSQL and synthetic media. Review
  migrations, permissions, data preservation, browser interactions and query
  profiles against the recorded baseline. Send defects to development.
- **Dependencies.** BANNER-01–07 and independent PM diff review.
  **Out of scope.** Production deployment, analytics or shared retailer data.
- **Acceptance criteria.** Record exact SHA, fixtures, commands, screenshots,
  responsive viewports, failures and retests. Confirm deployment compatibility,
  unchanged filters/prices/cart/checkout semantics for existing callers and
  stable costs with more banner groups. Outstanding high-impact defects block
  the move to Awaiting My Review.
- **Testing.** Automated Django/JavaScript suite and manual browser tests at
  approximately 390, 768 and 1440 px. Include lifecycle, responsive crops,
  permissions, expiry, targeted navigation, price and stock regressions,
  handling of in-scope demo content and zero analytics writes.
