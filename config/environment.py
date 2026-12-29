"""Validate explicit environment configuration without exposing its values."""

import ipaddress
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import validate_email
from django.http.request import validate_host


def required(env: Mapping[str, str], name: str, *, preserve: bool = False) -> str:
    value = env.get(name, "")
    if not value.strip() or value.strip().startswith("replace-"):
        raise ImproperlyConfigured(f"{name} must be configured with a non-placeholder value.")
    return value if preserve else value.strip()


def configuration(env: Mapping[str, str]) -> dict:
    secret = required(env, "DJANGO_SECRET_KEY", preserve=True)
    if len(secret) < 50:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must contain at least 50 characters.")
    debug = required(env, "DJANGO_DEBUG").lower()
    if debug not in {"true", "false"}:
        raise ImproperlyConfigured("DJANGO_DEBUG must be true or false.")
    hosts = [host.strip() for host in required(env, "DJANGO_ALLOWED_HOSTS").split(",")]
    for host in hosts:
        if host.startswith("[") and host.endswith("]"):
            try:
                valid = isinstance(ipaddress.ip_address(host[1:-1]), ipaddress.IPv6Address)
            except ValueError:
                valid = False
        else:
            valid = len(host) <= 253 and all(
                re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                for label in host.split(".")
            )
        if not valid:
            raise ImproperlyConfigured(
                "DJANGO_ALLOWED_HOSTS must list explicit hosts without ports."
            )
    port = required(env, "DB_PORT")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ImproperlyConfigured("DB_PORT must be an integer between 1 and 65535.")
    name = required(env, "DB_NAME")
    test_name = required(env, "DB_TEST_NAME")
    for setting, value in (("DB_NAME", name), ("DB_TEST_NAME", test_name)):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", value) or value in {
            "postgres",
            "template0",
            "template1",
        }:
            raise ImproperlyConfigured(
                f"{setting} must be a non-system ASCII database name of at most 63 characters."
            )
    if test_name == name or not test_name.startswith("test_"):
        raise ImproperlyConfigured("DB_TEST_NAME must start with test_ and differ from DB_NAME.")
    database = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": name,
        "USER": required(env, "DB_USER"),
        "PASSWORD": required(env, "DB_PASSWORD", preserve=True),
        "HOST": required(env, "DB_HOST"),
        "PORT": int(port),
        "TEST": {"NAME": test_name},
        "OPTIONS": {"connect_timeout": 5},
    }
    origin = env.get("CUSTOMER_ACCOUNT_ORIGIN", "").strip().rstrip("/")
    hostname = None
    if origin:
        try:
            parsed = urlsplit(origin)
            hostname = parsed.hostname
            port = parsed.port
            if hostname and ":" in hostname:
                hostname = f"[{hostname}]"
        except ValueError:
            raise ImproperlyConfigured("CUSTOMER_ACCOUNT_ORIGIN must be a valid origin.") from None
        if (
            parsed.scheme not in ({"https", "http"} if debug == "true" else {"https"})
            or not hostname
            or port == 0
            or not validate_host(hostname, hosts)
            or parsed.username is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ImproperlyConfigured(
                "CUSTOMER_ACCOUNT_ORIGIN must use an allowed storefront host."
            )
    email_host = env.get("CUSTOMER_SMTP_HOST", "").strip()
    email_port = env.get("CUSTOMER_SMTP_PORT", "587").strip()
    if not re.fullmatch(r"[0-9]{1,5}", email_port) or not 1 <= int(email_port) <= 65535:
        raise ImproperlyConfigured("CUSTOMER_SMTP_PORT must be between 1 and 65535.")
    email_user = env.get("CUSTOMER_SMTP_USER", "")
    email_password = env.get("CUSTOMER_SMTP_PASSWORD", "")
    if bool(email_user) != bool(email_password):
        raise ImproperlyConfigured("Configure both SMTP user and password or leave both blank.")
    email_from = env.get("CUSTOMER_EMAIL_FROM", "").strip()
    if email_from:
        try:
            validate_email(email_from)
        except ValidationError:
            raise ImproperlyConfigured("CUSTOMER_EMAIL_FROM must be an email address.") from None
    dev_outboxes = {}
    loopback = {"localhost", "127.0.0.1", "[::1]"}
    for kind in ("email", "phone"):
        name = f"CUSTOMER_DEV_{kind.upper()}_OUTBOX"
        enabled = env.get(name, "false").strip().lower()
        if enabled not in {"true", "false"}:
            raise ImproperlyConfigured(f"{name} must be true or false.")
        if enabled == "true" and (
            debug != "true"
            or hostname not in loopback
            or not all(host.lower() in loopback for host in hosts)
            or database["HOST"] not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ImproperlyConfigured(
                f"The customer {kind} outbox requires debug mode, loopback HTTP hosts, "
                "a loopback account origin and a local database."
            )
        dev_outboxes[name] = enabled == "true"
    if dev_outboxes["CUSTOMER_DEV_EMAIL_OUTBOX"]:
        email_from = email_from or "accounts@example.test"
    return {
        "CUSTOMER_ACCOUNT_ORIGIN": origin,
        **dev_outboxes,
        "CUSTOMER_GOOGLE_CLIENT_ID": env.get("CUSTOMER_GOOGLE_CLIENT_ID", "").strip(),
        "CUSTOMER_GOOGLE_CLIENT_SECRET": env.get("CUSTOMER_GOOGLE_CLIENT_SECRET", "").strip(),
        "CUSTOMER_PHONE_REGION": env.get("CUSTOMER_PHONE_REGION", "").strip().upper(),
        "CUSTOMER_PHONE_BACKEND": env.get("CUSTOMER_PHONE_BACKEND", "").strip(),
        "EMAIL_HOST": email_host,
        "EMAIL_PORT": int(email_port),
        "EMAIL_HOST_USER": email_user,
        "EMAIL_HOST_PASSWORD": email_password,
        "DEFAULT_FROM_EMAIL": email_from,
        "SECRET_KEY": secret,
        "DEBUG": debug == "true",
        "ALLOWED_HOSTS": hosts,
        # Quick Tunnel terminates HTTPS before forwarding to the local HTTP server.
        "CSRF_TRUSTED_ORIGINS": [
            f"https://{host}"
            for host in hosts
            if debug == "true" and host.endswith(".trycloudflare.com")
        ],
        "DATABASES": {"default": database},
    }
