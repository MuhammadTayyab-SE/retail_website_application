# WINV-01 — Weight inventory foundation and validation

GitHub issue [#78](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/78).
Development baseline `c7fb21c`. WINV-02 is the next implementation ticket after
this draft's review and QA handoff.

## Scope

- `catalog.weights` converts KG and G inputs to integer grams without rounding
  fractional grams. Purchase weights use the minimum-plus-increment rule.
- New explicitly typed Weight products use the existing default SKU and
  allocator. PostgreSQL prevents a second variant and blocks changing the
  inventory type of an existing product. They stay unpublished while the
  existing checkout still uses its original quantity contract.
- `WeightPurchaseRule` stores the independent price basis, minimum, increment,
  presets and custom-weight permission for the default SKU. Presets are
  validated and sorted before saving. Prices continue to live on the SKU.
- Migration `catalog.0023` adds the staged schema. It leaves existing KG and
  Each stock, order quantities and prices untouched. WINV-03 and WINV-07
  own the stock and order writer cutovers and must account for the legacy
  history in their respective plans.

## Preflight and validation

Running `python manage.py check_weight_inventory` uses read-only queries and
can run before migration `0023`. A read-only transaction on the local
development database reported zero KG products or SKUs, one archived KG
balance, three KG movements, and one historic KG order line. No regular
database migration or data change was made for this ticket.

Developer tests ran on the disposable PostgreSQL database
`test_retail_winv_dev` with `--keepdb --noinput`. All 138 tests in the weight,
variant, inventory, product, checkout, Shop and banner modules passed.
Independent QA should rerun the migration and focused tests against the
draft PR's exact SHA using a distinct database and user.
