# Going live checklist

The code is the same on your computer and on the live site. Only the settings below differ.
Do the steps in order. The last check tells you what is still missing.

## 1. What you need

- A Linux server or hosting plan with Python 3.13 and PostgreSQL 17 or newer.
- A domain name with HTTPS.
- An email sending account (SMTP host, user and password) for your domain.

## 2. Settings on the live server

Set these as environment variables of the server, not in a file that is in Git.

| Setting | Live value |
|---|---|
| `DJANGO_SECRET_KEY` | A new random key. Never reuse the one from your computer. |
| `DJANGO_DEBUG` | `false` |
| `DJANGO_ALLOWED_HOSTS` | Your domain, for example `your-store.example,www.your-store.example` |
| `DJANGO_BEHIND_HTTPS_PROXY` | `true` |
| `CUSTOMER_ACCOUNT_ORIGIN` | `https://your-store.example` |
| `DB_NAME`, `DB_TEST_NAME`, `DB_HOST`, `DB_PORT` | The live database |
| `DB_USER`, `DB_PASSWORD` | `retail_app` and its password (step 3) |
| `DB_SSLMODE` | `verify-full` or `require` if the database is on another computer |
| `CUSTOMER_EMAIL_FROM`, `CUSTOMER_SMTP_HOST`, `CUSTOMER_SMTP_USER`, `CUSTOMER_SMTP_PASSWORD` | Your email account |
| `CUSTOMER_DEV_EMAIL_OUTBOX` | Leave it out |
| `ADMIN_SIGN_IN_CODES` | `true`, after every worker and owner has an email address |
| `PUSH_PRIVATE_KEY` | The line printed by `python manage.py create_push_key`. Create it once for the live site and keep it, because a new key makes everyone turn notifications on again. |
| `MEDIA_ROOT` | A folder for uploaded pictures, outside the code and included in backups |

Create a secret key with:

```
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

## 3. Database

1. Create the database and run `python manage.py migrate` as the administrator, or restore a backup.
2. Run `deploy/database-accounts.sql`, then set a password for each account. The file explains how.
3. Use `retail_app` for the website. It can change the store's data, but it cannot delete tables,
   change the activity log or reach the server's files.
4. For later updates, run `migrate` with `DB_USER=retail_owner` and its password.
5. Do not open the database port to the internet.

## 4. Web server

Example for Linux. This part was written without a live server to test it on.

```
uv sync --frozen --no-dev
uv pip install gunicorn
python manage.py collectstatic --noinput
gunicorn config.wsgi --bind 127.0.0.1:8001 --workers 3 --threads 4
```

Nginx in front of it handles HTTPS, static files and very fast visitors:

```
limit_req_zone $binary_remote_addr zone=store:10m rate=10r/s;

server {
    listen 443 ssl;
    server_name your-store.example;
    client_max_body_size 50m;

    location /static/ { alias /path/to/store/staticfiles/; expires 1h; }
    location / {
        limit_req zone=store burst=100 nodelay;
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
    }
}
```

Do not add a location for uploaded pictures. The website decides which pictures are public.

## 5. Scheduled jobs

| How often | Command |
|---|---|
| Every minute | `python manage.py send_customer_account_email` (also sends order updates, staff alerts and campaigns) |
| Every night | `python manage.py clean_up` |
| Every night | `pg_dump -Fc` of the database, plus a copy of the `MEDIA_ROOT` folder, kept on another computer |

Restore one backup into a test database before opening, so that you know it works.

## 6. Check

```
python manage.py check --deploy
```

Fix every line that starts with `store.E`. The lines `security.W005` and `security.W021` are about
subdomains and can stay. Then place one order, sign up with a real email address, reset a password
and sign in to the admin. In the admin, press the bell, turn on notifications and send a test.

Browser notifications need HTTPS, and the server must be able to reach
`fcm.googleapis.com`, `*.push.services.mozilla.com`, `*.push.apple.com` and
`*.notify.windows.com` on port 443. On an iPhone the website must first be added to the Home
Screen (iOS 16.4 or newer).

After HTTPS has worked for a week, set `DJANGO_HSTS_SECONDS=31536000`.

## 7. Before the first customer

- Delete test orders, test customers and unused workers.
- Give every worker their own account and the smallest role that fits.
- Replace passwords that were used while developing.
