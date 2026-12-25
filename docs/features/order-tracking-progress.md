# Order tracking and fulfilment

Working branch: `deal_management`. Existing uncommitted deal work includes checkout, stock restoration, invoice snapshots and order templates.

| Ticket | Work and verification | Status |
| --- | --- | --- |
| OT-01 | Reviewed order snapshots, checkout transaction, admin status form, cash collection, browser ownership, audit log and stock restoration. | Initial audit |
| OT-02 | Preserve existing status IDs and separate manual distance review from the placed status. Add delivery enablement alongside pickup settings. | Implemented and regression tested |
| OT-03 | Use the existing transactional audit log. Record placement once after line creation. Add status overrides, reasons and reconciliation. | Started |
| OT-04 | Extend existing order lists, filters and details with assignment and assignment history. | Planned |
| OT-05 | Integrate order ownership, expiring revocable tracking links, guest verification and account orders. | Planned |
| OT-06 | Persist owner-scoped website notifications and read state. | Planned |
| OT-07 | Configure event subscriptions, delivery deduplication, retries, email and authorized WhatsApp templates. | Planned |
| OT-08 | Require cancellation confirmation and a reason; allow cancellation before fulfillment completes. Post-dispatch cancellation requires unpaid status and physical receipt. | Implemented and regression tested |
| OT-09 | Reuse SKU and bundle stock movements and order snapshots. Allow a carrier-return status only from Out for Delivery, restocking after receipt confirmation. Customer returns and refunds remain deferred. | Implemented and regression tested |
| OT-10 | Verify permissions, stock and payment idempotency, token expiry, notification retries and responsive layouts. | Planned |

Initial change in `checkout/services.py` records placement inside the existing atomic checkout, after the idempotent replay path. No migration for this increment. Existing manually reviewed distance orders also record entry into distance review. No historical timestamps were inferred.

After dispatch or failed delivery, staff must confirm the store received all goods before approving cancellation and restoring stock. Paid dispatched orders require payment reconciliation before cancellation. Cancellation reasons are retained in order activity. A Returned status records an undelivered carrier return; it does not change payment or trigger a refund.

## Manual confirmation and fulfilment settings

Checkout stores new delivery and pickup orders as placed. Manual distance review uses the saved checkout policy and remains mandatory at confirmation. Legacy distance-review records remain readable. Staff see the recommended next step in order details. Delivery proceeds to Delivered or can be marked Returned from Out for Delivery; pickup ends at Picked Up. Successfully delivered or collected orders cannot be cancelled.

Updated checkout models, forms, views, services, receipts, shipping labels, admin order details, confirmation template and regression tests. Shared labels and recommended paths live in `checkout/fulfilment.py`. Migration `checkout.0007_home_delivery_setting` enables home delivery for existing configurations. Applied to the development database.

83 checkout, admin-order and deal tests passed, including pickup-only checkout, concurrent confirmation, inventory and cash collection. Browser validation and broader tracking features are pending.
