"""Send Web Push notifications, as described in RFC 8291 (encryption) and RFC 8292 (VAPID).

The browser maker's push service only ever sees encrypted text. Using the cryptography package the
store already has avoids adding another package for two short, fixed recipes.
"""

import base64
import binascii
import json
import logging
import os
import time
from functools import lru_cache
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings

logger = logging.getLogger(__name__)
CURVE = ec.SECP256R1()
SENT, GONE, FAILED = "sent", "gone", "failed"
KEEP_SECONDS = 24 * 60 * 60
# Browsers hand us the address to send to. Only real push services may be contacted, or a visitor
# could make this server call any address, including ones inside our own network.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def decode(text):
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, TypeError, ValueError):
        raise ValueError("This is not valid base64url text.") from None


def public_bytes(key):
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def new_private_key():
    number = ec.generate_private_key(CURVE).private_numbers().private_value
    return encode(number.to_bytes(32, "big"))


@lru_cache(maxsize=4)
def signing_key(text):
    return ec.derive_private_key(int.from_bytes(decode(text), "big"), CURVE)


def push_ready():
    return bool(settings.PUSH_PRIVATE_KEY)


def public_key():
    """The key browsers need to subscribe. It is not a secret."""
    if not push_ready():
        return ""
    return encode(public_bytes(signing_key(settings.PUSH_PRIVATE_KEY).public_key()))


def valid_subscription(endpoint, p256dh, auth):
    try:
        link = urlsplit(endpoint)
        ec.EllipticCurvePublicKey.from_encoded_point(CURVE, decode(p256dh))
        secret = decode(auth)
        port = link.port
    except ValueError:
        return False
    host = link.hostname or ""
    return (
        link.scheme == "https"
        and port in (None, 443)
        and link.username is None
        and any(host == name or host.endswith(f".{name}") for name in PUSH_HOSTS)
        and len(secret) == 16
    )


def derive(length, salt, info, secret):
    return HKDF(hashes.SHA256(), length, salt, info).derive(secret)


def encrypt(payload, p256dh, auth, *, sender=None, salt=None):
    receiver = decode(p256dh)
    sender = sender or ec.generate_private_key(CURVE)
    salt = salt or os.urandom(16)
    ours = public_bytes(sender.public_key())
    shared = sender.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(CURVE, receiver)
    )
    secret = derive(32, decode(auth), b"WebPush: info\0" + receiver + ours, shared)
    key = derive(16, salt, b"Content-Encoding: aes128gcm\0", secret)
    nonce = derive(12, salt, b"Content-Encoding: nonce\0", secret)
    record_size = (4096).to_bytes(4, "big")
    sealed = AESGCM(key).encrypt(nonce, payload + b"\x02", None)
    return salt + record_size + bytes([len(ours)]) + ours + sealed


def authorization(endpoint):
    link = urlsplit(endpoint)
    sender = settings.DEFAULT_FROM_EMAIL
    parts = [
        {"typ": "JWT", "alg": "ES256"},
        {
            "aud": f"{link.scheme}://{link.netloc}",
            "exp": int(time.time()) + 12 * 60 * 60,
            "sub": f"mailto:{sender}" if sender else settings.CUSTOMER_ACCOUNT_ORIGIN,
        },
    ]
    text = ".".join(encode(json.dumps(part, separators=(",", ":")).encode()) for part in parts)
    key = signing_key(settings.PUSH_PRIVATE_KEY)
    r, s = decode_dss_signature(key.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
    signature = encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={text}.{signature}, k={public_key()}"


def send_push(subscription, message):
    """Return SENT, GONE when the browser no longer wants messages, or FAILED to try again."""
    if not valid_subscription(subscription.endpoint, subscription.p256dh, subscription.auth):
        return GONE
    headers = {
        "Authorization": authorization(subscription.endpoint),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(KEEP_SECONDS),
        "Urgency": "high",
    }
    if urlsplit(subscription.endpoint).hostname.endswith("notify.windows.com"):
        headers["X-WNS-Type"] = "wns/raw"
    try:
        response = requests.post(
            subscription.endpoint,
            data=encrypt(json.dumps(message).encode(), subscription.p256dh, subscription.auth),
            headers=headers,
            timeout=10,
            allow_redirects=False,
        )
    except requests.RequestException:
        logger.warning("A push service could not be reached.")
        return FAILED
    if response.status_code in (404, 410):
        return GONE
    if response.ok and not response.is_redirect:
        return SENT
    logger.warning("A push service refused a notification with status %s.", response.status_code)
    return FAILED
