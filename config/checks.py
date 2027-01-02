"""Going-live checks, run by `manage.py check --deploy`."""

from django.conf import settings
from django.core.checks import Error, Warning, register
from django.db import OperationalError, connection

from access.customer_auth import email_ready


@register(deploy=True)
def live_settings(app_configs, **kwargs):
    problems = []
    if not settings.BEHIND_HTTPS_PROXY:
        problems.append(
            Error("Set DJANGO_BEHIND_HTTPS_PROXY=true once HTTPS works.", id="store.E001")
        )
    if not settings.CUSTOMER_ACCOUNT_ORIGIN.startswith("https://"):
        problems.append(
            Error("Set CUSTOMER_ACCOUNT_ORIGIN to the store's https address.", id="store.E002")
        )
    if not email_ready():
        problems.append(
            Error("Set CUSTOMER_EMAIL_FROM and the CUSTOMER_SMTP_ values.", id="store.E003")
        )
    if not settings.ADMIN_SIGN_IN_CODES:
        problems.append(
            Warning("Set ADMIN_SIGN_IN_CODES=true to email staff sign-in codes.", id="store.W001")
        )
    if not settings.PUSH_PRIVATE_KEY:
        problems.append(
            Warning(
                "Set PUSH_PRIVATE_KEY to send browser notifications.",
                hint="Create one with manage.py create_push_key.",
                id="store.W002",
            )
        )
    return problems


@register(deploy=True)
def database_account(app_configs, **kwargs):
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolsuper OR rolcreaterole OR rolcreatedb, "
                "has_schema_privilege(current_schema(), 'CREATE') "
                "FROM pg_roles WHERE rolname = current_user"
            )
            powerful, can_change_tables = cursor.fetchone()
    except OperationalError:
        return [Error("The database cannot be reached.", id="store.E004")]
    if powerful or can_change_tables:
        return [
            Error(
                "DB_USER can change more than the store's data.",
                hint="Create the limited accounts in deploy/database-accounts.sql.",
                id="store.E005",
            )
        ]
    return []
