# CINV-08 — Exact cart and order quantities

Product detail, cart and checkout use a variant-specific line ID. Buyers can select 0.1 kg increments for weight and whole counts for packaged items. Browser arithmetic uses integer tenths and rounds each line's preview to PKR cents. Checkout validates bounded plain decimals, calculates authoritative line totals, preserves a unit snapshot, and deducts the exact ordered quantity. Old browser carts are cleared with a recovery message. Quotes return exact quantity and stock strings, and whole JSON numeric requests remain accepted.

Order details, receipts and labels format saved quantities and do not add weights to item counts. Forward migration preserves historical whole quantities and snapshot text with a blank unit. It does not infer a historical unit. The server rejects amounts or totals outside the persisted range.

Developer checks passed for system checks, migration drift and SQL generation, scoped lint, nine database-free Django tests, and 22 Node cart and checkout tests. PostgreSQL regressions are prepared for exact 0.1/0.3/1.2 kg orders, mixed units, overflow, one-time deduction, receipt/label output and historical quantity preservation.
