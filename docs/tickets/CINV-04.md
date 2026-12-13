# CINV-04 — Canonical variant cost, regular and sale pricing

## Implementation

- Use a variant's regular price unless its sale is active. Active sales require a lower nonnegative sale price. Cost is optional and is confined to staff-facing maintenance and audit data.
- Existing product forms maintain the default variant's pricing. The variant editor maintains prices for additional variants. Pricing changes appear in product history under the changed variant.
- Homepage and shop cards use the first active variant, preferring the default. SQL uses the same selection for sale filters and price sorting. Product detail and checkout use the explicitly selected variant, and orders preserve prices in line snapshots.
- Migration 0015 renames the old variant price and removes product-level prices. It stops on a populated catalog before altering any prices.

## Developer checks

Django system checks, migration drift checks, template and SQL compilation, scoped Ruff checks, JavaScript syntax, and all 20 cart and checkout Node tests passed. PostgreSQL migration and regression execution and authenticated browser checks remain pending. Regression assertions cover pricing bounds, inactive sale prices, the inactive-default display fallback, selected variant checkout, and private cost in product detail output.
