# WINV-02 — Admin product and SKU configuration

GitHub issue [#80](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/80).
This branch builds on [WINV-01 PR #79](https://github.com/MuhammadTayyab-SE/retail_website_application/pull/79)
until the foundation lands in development.

## Admin workflow

- Select Each or Weight in Basic Info when adding a product. The saved
  inventory type is read-only on existing products.
- A weight draft has a single default SKU and uses that SKU's existing
  Photos tab. Both the editor and the standalone variant route guard against
  creating more SKUs for that product.
- In Availability, set the minimum and increment in KG or G. Enter presets
  such as `250 g` and `1.5 kg` on separate lines, or allow a custom weight.
  The server revalidates all presets when a purchase rule changes.
- New weight drafts remain unpublished. WINV-03 will enable the weight stock
  writer. Until then, the shared stock writer rejects changes for weight
  drafts to keep their balances out of the legacy KG format.

## Validation

103 developer tests passed on the disposable `test_retail_winv_admin_dev`
PostgreSQL database. A browser test on the same isolated database saved weight
drafts at 1440, 768, and 390 px and verified the single-SKU layout, Photos tab,
and canonical presets. Independent QA of the draft PR remains pending.
