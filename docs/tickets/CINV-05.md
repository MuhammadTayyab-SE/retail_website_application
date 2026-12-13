# CINV-05 — Variant stock balances and movement history

The balance tracks on-hand and reserved quantities and the low-stock threshold for one variant. Available stock is computed from the balance. Movement records contain the signed amount, before and after balances, stock unit, variant and product identity, SKU, reason, actor and time. Deleting a variant archives its balance and retains movement snapshots.

All stock operations lock the parent product, then the variant, then the balance. Multi-line checkout must first lock its full set of products in ascending ID order, then its full set of variants in ascending ID order. Within product creation, record opening stock before setting the threshold in the same transaction. An existing operation key returns the original movement only when the request matches its original identity and amount. Manual adjustments require the explicit stock adjustment permission.

Developer checks passed for exact quantity parsing, Django system checks, migration drift and SQL generation, scoped Ruff, and diff whitespace. Tests for PostgreSQL constraints, rollback, archival, permissions and competing deductions are present and await an authorized test database. Checkout and existing stock writers switch to this ledger in CINV-06.
