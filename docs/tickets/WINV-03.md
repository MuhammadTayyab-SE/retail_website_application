# WINV-03 — Weight stock management and low-stock monitoring

GitHub issue [#81](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/81).
This change is part of the shared [WINV draft PR #79](https://github.com/MuhammadTayyab-SE/retail_website_application/pull/79).

## Behavior

- The existing stock writer uses canonical grams for configured Weight products
  and the existing units for Each and legacy KG products. Balance and movement
  constraints enforce whole grams and keep the existing legacy quantity limits.
- Staff can receive weight stock in KG or G, add or remove stock, set a count,
  record an opening balance, and set a low-stock threshold. Set-stock requests
  retain an operation key so retrying a previous count cannot overwrite a
  newer stock movement.
- Stock overview distinguishes no stock, stock below the purchase minimum,
  low stock and in stock. Inventory history identifies the movement's unit.
- Migration `catalog.0024` expands the existing ledger fields and constraints.
  Historical KG balances and movements keep their units. Weight products remain
  unpublished until checkout supports them.

## Validation

87 developer tests passed on isolated PostgreSQL across Weight inventory,
existing stock, product and checkout scenarios. A browser run verified mobile
opening stock, deductions, set-stock and threshold updates, and the desktop
below-minimum status. Independent QA of the shared draft remains pending.
