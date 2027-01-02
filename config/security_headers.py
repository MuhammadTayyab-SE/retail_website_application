"""Tell browsers to run only this store's own scripts."""

import secrets

from django.utils.functional import SimpleLazyObject

# Inline scripts need nonce="{{ request.csp_nonce }}". Inline styles are still allowed.
POLICY = {
    "default-src": "'self'",
    "img-src": "'self' data: blob:",
    "font-src": "'self' data:",
    "style-src": "'self' 'unsafe-inline'",
    "object-src": "'none'",
    "base-uri": "'self'",
    "frame-ancestors": "'self'",
    # Chrome also checks where a submitted form is redirected.
    "form-action": "'self' https://accounts.google.com",
}


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        nonce = SimpleLazyObject(lambda: secrets.token_urlsafe(16))
        request.csp_nonce = nonce
        response = self.get_response(request)
        policy = {**POLICY, "script-src": f"'self' 'nonce-{nonce}'"}
        response.headers.setdefault(
            "Content-Security-Policy", "; ".join(f"{key} {value}" for key, value in policy.items())
        )
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
        )
        return response
