"""Check the push key while settings load, before Django itself can be used."""

import base64
import binascii

P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def valid_private_key(text):
    try:
        data = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(data) == 32 and 0 < int.from_bytes(data, "big") < P256_ORDER
