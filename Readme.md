# Grocery application foundation

Python 3.13, Django 5.2 LTS and PostgreSQL 17+ are required. `/admin/` provides owner-only category management; `/categories/` lists active category paths. GET/HEAD `/health/` is process liveness only, independent of database availability: JSON `{"status":"ok"}`, Cache-Control no-store. Other health methods return 405; root and product routes return 404.

## Install and configure (PowerShell)

For local development, configure this checkout's ignored `.env` using `.env.example`
as the format reference. `manage.py` automatically loads that file; no separate
launcher or repeated environment setup is needed. Existing process variables take
precedence. Values are literal `KEY=value` entries with optional matching quotes;
full-line comments are supported, but interpolation and inline comments are not.
WSGI/ASGI deployments continue to require explicit process environment configuration.

With an installed project environment and configured local PostgreSQL:

```powershell
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py migrate --noinput
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --noreload
```

New feature worktrees receive a local copy of development's `.env` without replacing
an existing file. `.env` remains ignored by Git; independent QA still needs separate
database configuration. Never commit credentials. When a worktree uses the existing
development database, set its local `MEDIA_ROOT` to the absolute path of the
development checkout's existing `media` directory. Git does not copy uploaded
photos into worktrees. Restart the development server after changing `.env`;
an autoreloader child can inherit older environment values from its parent.

CINV-02's SKU registry and sequence are retained. CINV-03 makes variants the SKU/unit
and image owners, with automatic defaults and scoped galleries. Its forward migration
0014 removes obsolete Product/photo columns and rejects a populated catalog instead
of deleting or mapping records. Follow [CINV-03 setup](docs/tickets/CINV-03.md): use a
confirmed isolated target and obtain explicit approval before destructive schema or
test-runner operations. Never apply this against a shared development/staging/production
database. Run `python manage.py check_skus` after the current schema is installed; it
now checks live variant ownership against the retained registry. Historical CINV-02
preflight instructions apply to that earlier revision, not the current schema.

Alternatively, configure explicit process variables from this checkout, with uv and Python 3.13 available:

```powershell
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.uv-cache'
uv sync --frozen --python 3.13
$env:DJANGO_SECRET_KEY = uv run --frozen python -c "import secrets; print(secrets.token_urlsafe(64))"
$env:DJANGO_DEBUG = 'false'
$env:DJANGO_ALLOWED_HOSTS = 'localhost,127.0.0.1'
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '5432'
$env:DB_NAME = 'retail_dev'
$env:DB_TEST_NAME = 'test_retail_dev'
$env:DB_USER = 'retail_dev'
$localPassword = Read-Host 'Local database password' -AsSecureString
$env:DB_PASSWORD = [System.Net.NetworkCredential]::new('', $localPassword).Password
```

Lock pins Django 5.2.18 and dependencies. `.env.example` contains placeholders only; `manage.py` loads the checkout-local `.env` when present, without overriding process variables. Missing/blank/placeholder required values and malformed settings fail without echoing values. Secret keys need 50 characters; DEBUG is explicitly true/false; hosts exclude wildcards/ports; ports use ASCII integers 1–65535. Database names use lowercase ASCII letters/digits/underscores, begin with a letter, and have <=63 characters; system databases are rejected. Test name starts test_ and differs from development. Use synthetic local data, never production credentials/data.

## Initialize local PostgreSQL

Use an approved local PostgreSQL installation or workspace-local binaries; no system service is needed. For a NEW cluster only (preserve existing data), set pgBin to its bin directory:

```powershell
$pgBin = 'C:\path\to\postgresql\bin'
New-Item -ItemType Directory -Force .local | Out-Null
& "$pgBin\initdb.exe" -D "$PWD\.local\pgdata" -U postgres -W --auth=scram-sha-256 --encoding=UTF8
& "$pgBin\pg_ctl.exe" -D "$PWD\.local\pgdata" -l "$PWD\.local\postgres.log" -o '-h 127.0.0.1 -p 5432' start
& "$pgBin\psql.exe" -h 127.0.0.1 -p 5432 -U postgres -d postgres
```

At interactive psql, configure the local application role. The password prompt uses the same local password as DB_PASSWORD:

```sql
CREATE ROLE retail_dev LOGIN CREATEDB NOSUPERUSER NOCREATEROLE;
\password retail_dev
CREATE DATABASE retail_dev OWNER retail_dev;
\q
```

CREATEDB is needed locally for Django to create/drop the disposable test database. QA must use a separate approved cluster or role/development database/test database with synthetic data, separate checkout and test media root. Do not use --keepdb for independent clean validation. No SQLite fallback exists.

## Run and validate

With configuration set and PostgreSQL available:

```powershell
uv run --frozen python manage.py check
uv run --frozen python manage.py migrate --noinput
uv run --frozen python manage.py makemigrations --check --dry-run
uv run --frozen python manage.py test --verbosity 2
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen python manage.py runserver 127.0.0.1:8000 --noreload
```

In another terminal: `Invoke-RestMethod http://127.0.0.1:8000/health/`. Stop server with Ctrl+C; stop your local cluster with `& "$pgBin\pg_ctl.exe" -D "$PWD\.local\pgdata" stop`. Migrations now create Django authentication/session/admin tables and catalog categories. This is local development only; products, cloud and production hardening are future scope.

## Owner login and category management (MVP-003 / MVP-004)

After configuring the environment and running migrations, create your local owner interactively:

```powershell
uv run --frozen python manage.py createsuperuser
uv run --frozen python manage.py runserver 127.0.0.1:8000 --noreload
```

Open `http://127.0.0.1:8000/admin/`. Active staff Super Admins and workers with an
assigned role can sign in. Workers can use only their role's module/action permissions.
Logout uses the admin's POST form. No default account/password is provided.
For local admin CSS with `DJANGO_DEBUG=false`, first run `uv run --frozen python manage.py collectstatic --noinput`
and use `uv run --frozen python manage.py runserver 127.0.0.1:8000 --noreload --insecure`.
The `--insecure` flag is for local static asset serving only, never production. Alternatively,
set `DJANGO_DEBUG=true` for local development. Keep explicit allowed hosts configured.

Under Catalog > Categories, create names (up to 100 characters), optionally select a parent,
set sibling position (lower first) and toggle Active. Names are unique across the hierarchy,
ignoring case and surrounding whitespace. Cycles and negative positions are rejected.
Delete actions require confirmation. Deleting a parent also deletes its subcategories and their photos; deactivate entries when you want to retain them. An inactive parent hides all descendants
from `http://127.0.0.1:8000/categories/`, without changing their own active flags.
The public page includes an empty state; product management and broader storefront
styling remain future work.

Under Settings > Storefront details & policies, administrators with the catalog
storefront-settings permission can update the customer-facing store address, phone
number, social links, and six policy pages. Policy content is plain text and is
escaped when displayed. Blank policies remain unpublished; the shared customer
footer uses the configured contact details and links to each policy page.

The expanded MVP-003 implementation is in the isolated `retail-mvp-003` checkout on
`feature/mvp-003-roles-audit`. See [roles and audit notes](docs/tickets/MVP-003-roles-audit.md)
and the [original implementation history](docs/tickets/MVP-003-004.md).

Pure environment tests can run without a database: `uv run --frozen python -m unittest tests.test_foundation.EnvironmentTests -v`. This does not validate HTTP or PostgreSQL. Full tests include real PostgreSQL test-database verification and transaction rollback.

## Foundation validation history

Frozen dependency installation, Django system check, five pure configuration tests and lint/format checks ran successfully. Windows Application Control blocks both local PostgreSQL initdb and the psycopg binary DLL on this workstation; approved PostgreSQL and psycopg/libpq runtimes are required. Database migration/full Django tests and the documented runserver migration probe are blocked, not passed. Independent QA exercised the normal config.wsgi application through stdlib wsgiref without backend alterations: 11 HTTP scenarios passed on the prior candidate. This commit requires renewed QA; no browser result is claimed here. Do not bypass host controls or replace PostgreSQL with SQLite/cloud. See docs/tickets/MVP-001.md for evidence.

### Local category photos

Run `uv sync --frozen --python 3.13` and `uv run --frozen python manage.py migrate` after pulling the category-photo revision. Photos are stored under `media/categories/` by default; set `MEDIA_ROOT` locally to use another folder. Media stays gitignored. The admin serves images through its authenticated category-photo endpoint, including when DEBUG is false. Upload a JPEG, PNG or WebP up to 8 MB, adjust the square preview and save. The original image is retained; saved position/zoom controls thumbnail display. Removing/replacing a photo deletes the previous local file after a successful save.


### Category administration updates

Run `python manage.py migrate` after pulling to apply migrations 0003 and 0004.
Parent Categories and Categories have separate admin lists. Independent categories
remain supported; parent selectors offer only parent entries. Existing records
used as parents are classified automatically; historical empty parents cannot be
distinguished from independent categories without identifying them.

Search/status/parent filters update the table automatically. Counts distinguish
visible rows, matching rows and the overall total. Status indicators are read-only;
Save order updates positions. Category photos use a circular position/zoom preview
and equal-height desktop panels. Settings contains Change password; the sidebar
account menu contains Sign out.

Delete opens an in-place confirmation popup listing affected items. Confirming a
parent deletion removes all descendants and schedules photo removal after commit.
The server confirmation page remains a fallback when JavaScript is unavailable.

### Workers, roles and activity logs

Run `python manage.py migrate` to apply access migration 0001 and catalog migration
0005. Sign in as your existing Super Admin, open Roles and choose module/action
permissions, then open Workers to create an account and assign its role. Categories
and Parent Categories have separate view/add/change/delete permissions. Workers
without an assigned role cannot sign in. Access changes apply on the next request.

Only Super Admin manages accounts, roles and the Activity log. Passwords are hashed
and never displayed; use Set a new password on an employee account to reset it.
Workers can change their own password in Settings. Deactivate employees rather than
deleting their attribution history. Record history on category forms shows who
created/updated the entry and when; legacy creation values remain unknown.

Product persistence is a later MVP-005 feature and must inherit the provided
attribution foundation. No Product CRUD is introduced by MVP-003.

## Products (CINV-03 feature branch)

Use the approved isolated setup described above before migrating. Product creation
automatically creates one default variant and generates its SKU. Products retains
the simple details/default-gallery form; its variant cards open a scoped editor
for additional packages, barcodes, units and separate galleries. Inventory units
are kg or each; package content such as 500 ml is a separate label. Each gallery
supports multiple uploads, individual removal, ordering and a primary image.
Product action permissions govern this workflow. The full four-tab layout remains
CINV-09. Existing product pricing/shared stock remain until CINV-04/06.

The dashboard includes product counts and recent products; lists paginate at
25 rows with search and status/category/unit filters. See
[CINV-03 evidence](docs/tickets/CINV-03.md) for current checks and limitations;
older MVP ticket evidence describes those earlier revisions only.

## Customer account email

For local signup testing without SMTP, set `DJANGO_DEBUG=true`, restrict
`DJANGO_ALLOWED_HOSTS` to loopback hosts, and set
`CUSTOMER_ACCOUNT_ORIGIN=http://127.0.0.1:8001` and
`CUSTOMER_DEV_EMAIL_OUTBOX=true` for both Django and the email worker. Start
Django on the matching port and enable registration in Retail Admin. Open
**Create account** from the storefront sign-in page. The email worker puts
verification messages in the ignored `.local/customer-outbox` directory.

Apply the access migrations before enabling registration. In Retail Admin, open
**Settings Overview ? Customer authentication**. Registration starts closed.
Configure a storefront origin, sender address, and SMTP transport through
`CUSTOMER_ACCOUNT_ORIGIN`, `CUSTOMER_EMAIL_FROM`, and `CUSTOMER_SMTP_HOST`.
SMTP uses STARTTLS. Set `CUSTOMER_SMTP_PORT` if the relay differs from 587 and
configure `CUSTOMER_SMTP_USER` and `CUSTOMER_SMTP_PASSWORD` together if needed.
Keep credentials in environment configuration. The readiness indicator checks
configuration. Confirm provider delivery separately before opening registration.

The storefront origin must use an allowed host. Production account requests
require a configured HTTPS origin and HTTPS transport. Configure the reverse
proxy to report HTTPS to Django through trusted deployment settings before
enabling signup. Exclude verification and reset URL paths from request logs or
redact their token suffixes. Keep browser access to the existing storefront and
the email origin on the same host. Tests use Django's in-memory email backend
and synthetic identities.
Schedule `python manage.py send_customer_account_email` at least once a minute.

Registration, verification resends and password resets queue delivery requests
without contacting SMTP from the web request. The worker retries delivery and
discards expired or stale requests. It generates links at send time, so the queue
stores no plaintext verification or reset secrets.


Existing verified customers can always sign in with their password. Keep recovery
email available whenever customer accounts exist. The registration switch controls
new accounts. Run `python manage.py purge_customer_auth_throttles` periodically to
remove expired rate-limit rows. When using an HTTP proxy, configure client-IP
handling at the trusted proxy/server boundary. The application uses REMOTE_ADDR
and does not accept forwarded client addresses from arbitrary requests.

### Google sign-in

Create a Google OAuth web application and register
`<CUSTOMER_ACCOUNT_ORIGIN>/account/google/callback/` as its authorized redirect
URI. Set `CUSTOMER_GOOGLE_CLIENT_ID` and `CUSTOMER_GOOGLE_CLIENT_SECRET` through
deployment secrets. Enable Google sign-in in Retail Admin under **Settings
Overview → Customer authentication**. Keep the Google callback query string
out of proxy, application access and analytics logs.

The registration switch also controls new Google accounts. Existing customers
link Google from **My account**, after confirming their password. A Google
account with an externally hosted email must confirm the storefront's
verification email. Google-only customers can set a local password through
the reset email if they lose access to Google or the administrator disables it.

### Checkout contact numbers and account phone verification

Checkout accepts international numbers and stores them in E.164 format. Set
`CUSTOMER_PHONE_REGION` to the store's two-letter numbering region if shoppers
should be able to enter local numbers without a country code.

Run `uv sync --frozen` in the worktree after pulling the checkout changes. The
locked `phonenumberslite` package provides the `phonenumbers` import. Run Django
with `uv run --frozen python manage.py` or the worktree's `.venv` interpreter.

Apply access migration 0006. A production SMS/WhatsApp provider still needs to
be selected and configured. Set `CUSTOMER_PHONE_BACKEND` to the import path of
the retailer's configured backend class. The class implements
`ready(channel)` for local configuration readiness and
`send(channel=..., phone=..., code=...)` for delivery. The two channel
identifiers are `sms` and `whatsapp`. Return true only on confirmed acceptance
by the delivery service. Keep calls time-bounded and credentials in deployment
secrets. Exclude verification requests and responses from body logging.

After checking live delivery, enable the channel or channels in **Settings
Overview → Customer authentication** and choose the preferred channel.
Checkout requires a valid contact number from guests and signed-in customers. Verification is available separately in the customer account.
If delivery fails, shoppers can retry or choose another enabled channel.
Phone verification requests use HTTPS in production.

For local account phone verification testing without a provider, set
`CUSTOMER_DEV_PHONE_OUTBOX=true` in the worktree?s `.env`, leave
`CUSTOMER_PHONE_BACKEND` empty, and enable SMS in Customer authentication.
Restart Django. Request a code in the account?s phone form, then open the latest `.txt`
file in `.local/customer-phone-outbox/` and enter its code. This requires
debug mode, loopback storefront hosts and origin, and a local database.

Schedule `purge_customer_auth_throttles` to clean up expired challenges.

### Guest order tracking and claims

Apply checkout migration 0008. The existing `send_customer_account_email`
worker also delivers guest tracking and claim links. Redact the token suffix on
`/track-order/confirm/` in request logs. The same scheduled cleanup command
removes expired order challenges.

Guest tracking shows current status and recorded activity after confirmation.
To claim a previous guest order, customers confirm the link sent to the address
on that order and sign in with matching verified contact details. If contact
details differ or the original email is missing, the store must handle the
request through support.

### Saved carts and Buy Again

Apply checkout migration 0009. The store transfers the current browser cart
when a verified shopper signs in, and saves the combined cart to the account.
An expired or unavailable line is reported during transfer or reordering.
The storefront uses current prices and stock, and checkout verifies them again
before placing the order.
