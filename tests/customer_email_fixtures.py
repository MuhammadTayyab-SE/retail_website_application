import re

from django.core import mail


def emailed_code(body=None):
    """Read the verification code from a message, by default the latest one sent."""
    body = mail.outbox[-1].body if body is None else body
    return re.search(r"code is (\d{6})\b", body)[1]
