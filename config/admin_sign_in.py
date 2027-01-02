"""An emailed code as a second step after a correct admin password."""

import secrets

from django import forms
from django.contrib.auth import get_user_model, login
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache

from access.customer_auth import allowed_attempt, email_ready
from access.customer_forms import CustomerCodeForm

STAFF_CODE = "staff_sign_in_code"
STAFF_CODE_MINUTES = 10


class AdminCodeForm(CustomerCodeForm):
    code = forms.CharField(
        label="Sign-in code",
        max_length=20,
        error_messages={"required": "Enter the 6-digit code."},
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric", "autofocus": True}
        ),
    )


def code_verifier(user, code):
    # The password is part of it, so changing the password cancels codes already sent.
    return salted_hmac(
        "staff-sign-in-code", f"{user.pk}:{user.password}:{code}", algorithm="sha256"
    ).hexdigest()


def send_sign_in_code(request, user, next_url):
    if not user.email:
        raise ValidationError(
            "This account has no email address for the sign-in code. Ask the store owner to add it."
        )
    if not email_ready():
        raise ValidationError("Sign-in codes cannot be sent. Ask the store owner to check email.")
    if not allowed_attempt(request, "admin-code-email", user.pk, subject_limit=10, ip_limit=60):
        raise ValidationError("Too many sign-in codes requested. Try again in 15 minutes.")
    code = f"{secrets.randbelow(10**6):06d}"
    try:
        send_mail(
            "Your admin sign-in code",
            f"Your admin sign-in code is {code}\n\n"
            f"It expires in {STAFF_CODE_MINUTES} minutes. If you are not signing in, someone else "
            "knows your password. Change it and do not share this code.",
            None,
            [user.email],
        )
    except OSError:
        raise ValidationError("The sign-in code could not be sent. Try again shortly.") from None
    request.session[STAFF_CODE] = {
        "user": user.pk,
        "verifier": code_verifier(user, code),
        "expires": timezone.now().timestamp() + STAFF_CODE_MINUTES * 60,
        "next": next_url,
    }


class AdminPasswordView(LoginView):
    """Accept the password, but sign in only after the emailed code."""

    def form_valid(self, form):
        try:
            send_sign_in_code(self.request, form.get_user(), self.get_success_url())
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        return HttpResponseRedirect(reverse("admin:login-code"))


@never_cache
def admin_sign_in_code(request, site):
    pending = request.session.get(STAFF_CODE)
    user = get_user_model().objects.filter(pk=pending["user"]).first() if pending else None
    if not user or pending["expires"] <= timezone.now().timestamp():
        request.session.pop(STAFF_CODE, None)
        return HttpResponseRedirect(reverse("admin:login"))
    form = AdminCodeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if not allowed_attempt(request, "admin-code", user.pk, subject_limit=10, ip_limit=60):
            form.add_error("code", "Too many attempts. Try again in 15 minutes.")
        elif (
            user.is_active
            and user.is_staff
            and constant_time_compare(
                pending["verifier"], code_verifier(user, form.cleaned_data["code"])
            )
        ):
            del request.session[STAFF_CODE]
            login(request, user)
            return HttpResponseRedirect(pending["next"])
        else:
            form.add_error("code", "This code is incorrect.")
    return TemplateResponse(
        request,
        "retail_admin/login.html",
        {**site.each_context(request), "title": "Sign-in code", "code_form": form},
    )
