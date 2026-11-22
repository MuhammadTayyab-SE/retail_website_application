# CINV-10 — Catalog and Inventory module navigation

The existing sidebar groups Parent Categories, Categories, Products, Brands and View Catalog under Catalog. Inventory has separate Stock Overview, Adjustments and History entry points. These use the stock workspace and ledger from the earlier tickets, with role-appropriate row actions, active navigation and direct-route permission checks. Dashboard, Orders, Team and Security, Settings and the existing responsive scrollbar retain their shell positions.

Product list, product editor/gallery, catalog grid and inventory badge styles render on the pages that use them. Product editor scripts and Brand and Order assets stay with their own templates. The existing receive-stock route remains available under its existing authorization.

Developer checks passed for system checks, module stylesheet tests, URL reversal, scoped lint and template compilation. Separate database-backed sidebar authorization and browser viewport checks are queued.
