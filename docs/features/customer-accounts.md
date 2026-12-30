# Customer Account Management

## Discovery at development 33854d9

Reviewed the supplied implementation prompt, applicable repository and role instructions, requirements, decisions, architecture, checkout, inventory plan and order-tracking notes. The local PostgreSQL schema has the Django user, worker profile, order and order-item tables. It has no customer profile table. Schema inspection read table names only.

| Area | Existing behavior and implementation gap |
| --- | --- |
| CA-01, CA-02 email and CA-10 | Django users, password hashing, sessions, staff login and role permissions exist. The storefront account control is a placeholder. Customer identity, verification/recovery, Google identity and runtime authentication settings are missing. |
| CA-02 phone, CA-03 and CA-04 | Guest checkout supports delivery/pickup and cash payment, validates contact fields and captures snapshots. Phone syntax validation does not prove ownership. Guest and customer verification and provider selection are missing. |
| CA-05 and order history | Orders already have optional user ownership, guest session binding, immutable line and policy snapshots, private receipt/PDF routes and staff status activity. Track My Order is a landing page. Customer history, guest proof and claim, customer cancellation and customer-facing timeline are missing. Carrier returns already restore inventory in their own workflow. |
| CA-06 and CA-07 | Cart lives in browser session storage. Checkout reprices live SKU and deal lines, validates shared stock and records movements. Wishlist is presentation-only. Server-owned carts, safe reconciliation, repeat purchases and private lists are missing. |
| CA-08 | Catalog and order/bundle purchase records exist. Verified-purchase reviews, moderation and return-adjusted eligibility are missing. |
| CA-09, notifications and admin | Retail Admin has workers, roles, audit history and orders. Workers currently reads all Django users. Customer management, deletion requests, notification outbox and channel preferences are missing. |
| Customer returns and refunds | Carrier return is separate from item-level customer returns. This branch has no customer return/refund model or eligibility service to integrate. Reuse the approved module once available. |

## Customer account portal follow-up

This assessment applies to `feature/customer-email-auth`. The Shera Store Customer Account HTML governs the account layout and interactions. Keep the shared storefront and use customer-owned Django records.

| Ticket | Depends on | Acceptance criteria |
| --- | --- | --- |
| ACCOUNT-05A Account workspace | ACCOUNT-05 | Group available account links in a desktop sidebar and collapsible mobile menu. Show bounded dashboard data, verification status, and links to the relevant account pages. Keep the storefront header and footer. |
| ACCOUNT-05B Checkout draft and saved addresses | ACCOUNT-05A, ACCOUNT-04 | Restore manually edited checkout fields across review and sign-in. Use profile and default address values for missing fields. Let customers choose, enter or optionally save an address. Preserve phone, pickup, pricing and inventory validation. |
| ACCOUNT-09A Account wishlist integration | ACCOUNT-05A, ACCOUNT-09, STOREFRONT-03 | Render the synchronized wishlist inside the account shell. Preserve the guest flow and existing successful-merge and retry behavior. |
| ACCOUNT-06A Orders and Buy Again entry points | ACCOUNT-05A, ACCOUNT-06, ACCOUNT-07, ACCOUNT-08 | Search and filter owned orders, reach tracking and receipts, and use the existing cart service for repeat orders and selected lines. |
| ACCOUNT-10 Customer returns | ACCOUNT-06A | Integrate approved item eligibility, reason and evidence requirements, partial decisions and refunds. See the blocked dependency below. |
| ACCOUNT-11 Reviews | ACCOUNT-10, ACCOUNT-06A | Enforce verified and return-adjusted purchase eligibility, one review per product, and moderation before public display. |
| ACCOUNT-12 Notifications | ACCOUNT-06A, ACCOUNT-10 | Show order and return events in an owner-scoped inbox with read state and add configured, retryable external delivery. |
| ACCOUNT-13 Security and admin | ACCOUNT-05A, ACCOUNT-10 | Reauth for sensitive actions. Provide deletion request review and withdrawal, preserve commercial records, and use existing admin permissions. |
| ACCOUNT-14 Regression and final review | All applicable tickets | Produce browser and automated regression evidence. Independent QA remains paused at the owner's request. |

The implemented portal changes cover ACCOUNT-05A, ACCOUNT-05B, ACCOUNT-09A and ACCOUNT-06A. Targeted developer checks covered profile and address forms, draft precedence across guest sign-in, optional address saving, address snapshot integrity, order filters and timelines, Buy Again entry points, wishlist permissions, Google authentication and checkout verification. Independent QA remains paused.

No approved item-level return/refund implementation was found on the checked repository branches. The existing carrier flow restores inventory when the store receives a shipment back. ACCOUNT-10 still needs the approved return module and its commercial rules. Reviews, return notifications, customer deletion handling and their admin workflows remain dependent on that work.

## Implementation constraints

- Keep Django's user as the authentication and order ownership key. Add a customer-only profile in the existing access app with database-enforced canonical email uniqueness. Customer login will resolve the profile and use Django password checks and session APIs. Worker usernames and emails are independent. Exclude customer profiles from Worker management and keep customer access out of staff login.
- Keep order and item records intact. Add no customer backfill from order contacts and treat legacy ownership as unverified. Preserve the existing status codes and checkout pricing, bundle and stock rules. Use explicit, order-specific proof for guest tracking and claims.
- Keep verified email as the account identity. Contact phone fields use the retailer's default numbering country and store valid submissions in E.164. Checkout requires a valid contact number. Guest order access and claims require confirmation through the order contact email. Keep test email transports isolated and confirm Google credentials and return module availability before dependent rollout.
- Initial ticket touches access models, the Retail Admin registration and worker isolation, one additive PostgreSQL migration, and targeted identity/permission tests. Introduce verification, external identities and provider settings when their workflows are implemented.
- Use one active ticket, a draft PR targeting development, independent PM review and QA on the exact SHA, and owner-approved merge. GitHub issue #14 is the historical MVP order-access ticket. The following work covers the additional customer account requirements. No ticket is Done before its approved merge.

## Implementation tickets

### [ACCOUNT-01](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/93) - Add the customer identity foundation and admin directory

**In QA**. Dependencies are Discovery.

- Keep the Django user and Order.user relation. Add an opt-in customer profile with database-enforced canonical email uniqueness and an unverified default.
- Expose a paginated, read-only directory under Retail Admin with its own view permission and masked list email. Keep customer users outside Workers and outside staff login.
- Verify fresh migrations, case duplicates, staff compatibility and unauthorized access.

Developer verification used disposable PostgreSQL test databases and synthetic accounts.
The baseline foundation, admin and checkout suite passed 72 tests. The full
Django suite passed 415 tests. The four new foundation tests and all 31 JavaScript
tests passed. Django system checks and migration drift checks passed. Ruff passed
for edited Python files. Chrome verified directory search, masked list emails
and read-only details at 1440, 768 and 390 px. Independent PM review and QA are pending.

### [ACCOUNT-02](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/94) - Configure customer authentication and verified email flows

**In QA**. Dependencies are ACCOUNT-01.

- Add verified email registration, resend, login/logout, reset and password change using Django credentials and purpose-bound expiring single-use proofs.
- Verify registration emails with a 6-digit code (user decision 2026-12-30, replacing the emailed link): 10-minute expiry, single use, 5 wrong tries, 60-second resend wait, 5 resends an hour, keyed hash at rest, and immediate background delivery with the scheduled command as retry. Passwords remain the normal sign-in.
- Add retailer-local admin controls for registration, sign-in and recovery availability with runtime email readiness, redacted status and audited changes.
- Test normalization, invalid/expired/replayed tokens, throttling, enumeration-safe feedback, sessions, disabled accounts and staff isolation with a test transport.

Developer verification passed all 426 Django tests and 31 JavaScript tests,
migration drift checks, and Ruff. Chrome completed signup, email confirmation
and sign-in at 1440, 768 and 390 px using an in-memory email backend.
Live rollout requires a configured HTTPS storefront origin and SMTP transport,
the scheduled email worker, and enabling registration in Settings Overview.
Independent PM review and QA are pending.


### [ACCOUNT-03](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/95) - Add Google sign-in and secure account linking

**In QA**. Dependencies are ACCOUNT-02.

- Use a maintained Django-compatible OIDC integration and validated verified identity, issuer, audience, state, nonce and expiry checks.
- Link on stable subject only after authorized account proof. Handle conflicts, denied consent and Google-only recovery. Runtime disabling must preserve access.
- Test callbacks, conflicting identity/email, provider disablement and secret handling.

Developer verification passed 433 Django tests, 31 JavaScript tests, migration
drift checks, and Ruff. Chrome exercised the Google button, authorization
redirect, and cancelled consent at 1440, 768, and 390 px with a simulated
provider. Signed-token tests exercised the real validation library with a
synthetic key. Apply migration 0005 and register the retailer's Google OAuth
callback before enabling live sign-in. Independent PM review and QA are pending.

### [ACCOUNT-04](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/96) - Historical phone ownership verification

The current requirements supersede this ticket. ACCOUNT-PHONE-01 and ACCOUNT-PHONE-02 cover contact formatting and retirement of the verification interface.

**In QA**. Dependencies are ACCOUNT-02.

- Add bounded runtime channel configuration, E.164 normalization, expiring protected OTPs and atomic consumption with resend, attempts and abuse limits.
- Bind proof to the exact number and account or guest session. The existing verification workflow remains separate from order creation for both shopper types.
- Test both channels and fallback, replay, concurrent verification, changed numbers and checkout/guest/COD regressions.

Developer verification passed 438 Django tests, 31 JavaScript tests, migration
drift checks, and Ruff. Chrome verified SMS and WhatsApp controls at 1440, 768,
and 390 px using a test transport. Live delivery requires a selected provider
and credentials. No production provider has been selected. The final regression
suite passed 459 Django tests, including production HTTPS enforcement. Independent PM review
and QA are pending.

### [ACCOUNT-05](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/97) - Build account navigation, dashboard, profile and addresses

**In QA**. Dependencies are ACCOUNT-02, ACCOUNT-04.

- Replace placeholder account controls with a responsive, verified and owner-scoped account workspace using the existing storefront.
- Support verified email changes, phone state, password management and saved addresses with transactional default selection. Keep historical order addresses intact.
- Verify redirects, session behavior, cross-customer access, address defaults and responsive interaction.

Developer verification passed 442 Django tests, 31 JavaScript tests, migration
drift checks, and Ruff in the worktree's synced virtual environment. Chrome
verified sign-in, the account menu, and saving an address at 1440, 768, and 390 px.
Apply migration 0007 before using the workspace. Independent PM review and QA
are pending.

### [ACCOUNT-06](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/98) - Add customer order history, timeline and receipts

**In QA**. Dependencies are ACCOUNT-05.

- Add filtered paginated owner-only history and details with recorded status activity, payment status, SKU/bundle snapshots and accurate totals.
- Reuse receipt downloads and existing eligible cancellation workflow. Preserve existing statuses, manual confirmation and stock movements.
- Test owner isolation, pagination, legacy status history, removed items, cancellations and immutable historical values.

Developer verification passed all 446 Django tests and 31 JavaScript tests.
Chrome verified filtering, private order details, recorded status activity,
and the receipt link at 1440, 768, and 390 px. Customers can cancel their own
unpaid orders before dispatch using the existing inventory restoration service.
Independent PM review and QA are pending.

### [ACCOUNT-07](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/99) - Add verified guest tracking and previous-order claims

**In QA**. Dependencies are ACCOUNT-04, ACCOUNT-06.

- Connect Track My Order to expiring order-specific proof. Reveal no order data before verified contact or authorized proof.
- Match eligible prior orders only after verified contact and order-specific proof. Claim once under lock, preserve snapshots and record minimal audit history.
- Test guessed numbers, legacy missing contact, duplicate and concurrent claims and existing guest receipt access.

Developer verification passed 450 Django tests, 31 JavaScript tests, Ruff,
and migration drift checks. Chrome completed the guest tracking and email
confirmation flow at 1440, 768, and 390 px using the test email backend.
Concurrent claim tests verified a single ownership assignment and audit entry.
Checkout migration 0008 and the existing email worker are required.
The account portal follow-up checks the intended verified account on both
confirmation methods and directs successful claimants to their newly owned order.
Independent PM review and QA are paused.

### [ACCOUNT-08](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/100) - Add owned carts and Buy Again

**In QA**. Dependencies are ACCOUNT-06.

- Persist a private signed-in cart and reconcile the current browser cart during sign-in without losing unrelated valid lines.
- Repeat individual lines or whole orders using current SKU, weight, quantity, price, stock and deal validity. Report invalid lines without substituting items.
- Test merge boundaries, stale prices/SKUs/deals, concurrency and existing checkout.

Developer verification passed all 454 Django tests, 31 JavaScript tests, Ruff,
and migration drift checks. Chrome verified browser basket transfer, Buy Again,
and checkout quantity at 1440, 768, and 390 px. Apply checkout migration 0009.
Independent PM review and QA are pending.

### [ACCOUNT-09](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/101) - Add wishlist and named shopping lists

**In QA**. Dependencies are ACCOUNT-08.

- Add one wishlist and multiple private, paginated named lists with product/SKU entries and defined uniqueness.
- Expose owner-scoped edits and add-to-cart actions using current cart validation, including partial results for bulk add.
- Test multiple lists, duplicate entries, unavailable items and ownership.

Developer verification passed all 458 Django tests, 31 JavaScript tests, Ruff,
and migration drift checks. Chrome verified list creation, saving a product, and
adding saved items to the cart at 1440, 768, and 390 px. Apply checkout migration
0010. Independent PM review and QA are pending.

### [ACCOUNT-10](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/102) - Integrate eligible customer returns and refunds

**Blocked**. Dependencies are ACCOUNT-06, ACCOUNT-07.

- Integrate the approved item-level return/refund module when present. Preserve windows, reason and evidence configuration, bundle allocation and manual item-level approval.
- Expose private eligible requests and decisions without internal data. Exercise quantities, duplicate prevention, evidence requirements and refund accuracy.

The existing carrier return action confirms receipt of goods and restores stock.
It has no item-level eligibility, evidence, approval, or refund records for the
account to consume. The owner needs to identify the approved implementation
branch or ticket, or decide whether a separate implementation ticket is needed.
ACCOUNT-11 through ACCOUNT-14 depend on this work.

### [ACCOUNT-11](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/103) - Add verified-purchase product reviews and moderation

**Backlog**. Dependencies are ACCOUNT-06, ACCOUNT-07, ACCOUNT-10.

- Qualify delivered owned or claimed purchases, including eligible bundle components. Exclude fully returned-only purchases using the return module.
- Enforce one review per customer/product, moderation permissions and safe public display with bounded aggregates.
- Test verified ownership, duplicate submissions, moderation, return eligibility and escaped review text.

### [ACCOUNT-12](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/104) - Add order notifications and channel administration

**Backlog**. Dependencies are ACCOUNT-06, ACCOUNT-07, ACCOUNT-10.

- Add private paginated notifications with read state and customer channel preferences, plus audited admin template and channel settings.
- Reuse actual order/return events. Deliver through configured channels after commit with durable retries and idempotency. Keep OTP settings separate.
- Test failure/retry, duplicate prevention, guest delivery, safe template rendering and permissions.

### [ACCOUNT-13](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/105) - Add account deletion requests and customer support actions

**Backlog**. Dependencies are ACCOUNT-05, ACCOUNT-06, ACCOUNT-10.

- Allow recent-authenticated customers to submit, view and withdraw pending deletion requests. Add separately authorized review and deactivation with session revocation.
- Complete deletion only under retailer-approved retention rules. Remove eligible profile data while preserving orders, payments, returns and invoices.
- Test duplicate requests, withdrawals, review permissions, unresolved orders, revocation and staff protection.

### [ACCOUNT-14](https://github.com/MuhammadTayyab-SE/retail_website_application/issues/106) - Run independent customer account QA and document rollout

**Backlog**. Dependencies are ACCOUNT-03, ACCOUNT-04, ACCOUNT-07, ACCOUNT-09, ACCOUNT-10, ACCOUNT-11, ACCOUNT-12, ACCOUNT-13.

- Run the full PostgreSQL and browser regression suite plus independent QA against the release SHA. Verify authorization, replay, rate limits and bounded queries.
- Document migrations, provider prerequisites, retention and rollout. Map CA-01 through CA-10 to tested evidence and record unresolved dependencies.
