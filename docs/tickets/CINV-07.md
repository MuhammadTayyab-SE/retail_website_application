# CINV-07 — Stock overview, adjustments and history

The Stock workspace lists each live variant, with search by product, variant or SKU and filters for low, unavailable, in-stock and archived records. The overview displays on-hand, reserved, available and threshold quantities. The history view shows the recorded item and SKU, actor, signed amount, reason, and before/after quantities. Deleted variants retain readable history.

Stock readers can view balances and history. The adjustment permission enables the signed adjustment form. Its server-side checks reject invalid precision, zero changes, insufficient stock and missing reasons. Repeated submissions use the same existing ledger operation. The product +Stock action still handles shipment receipts.

Stock routes, template compilation, system checks, and scoped lint passed. Tests for filters, permissions, CSRF, replay and archived stock are prepared for PostgreSQL. Browser interaction and viewport checks remain pending.
