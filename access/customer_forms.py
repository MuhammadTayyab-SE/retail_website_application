from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from access.customer_auth import normalize_email
from access.models import CustomerAddress
from access.phone_fields import PhoneNumberField


class CustomerEmailForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "email"}))

    def clean_email(self):
        return normalize_email(self.cleaned_data["email"])


class CustomerCodeForm(forms.Form):
    code = forms.CharField(
        label="Verification code",
        max_length=20,
        error_messages={"required": "Enter the 6-digit code."},
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}),
    )

    def clean_code(self):
        code = "".join(self.cleaned_data["code"].split())
        if len(code) != 6 or not (code.isascii() and code.isdigit()):
            raise forms.ValidationError("Enter the 6-digit code.")
        return code


class CurrentPasswordForm(forms.Form):
    password = forms.CharField(
        strip=False,
        max_length=4096,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class CustomerSignInForm(CustomerEmailForm, CurrentPasswordForm):
    field_order = ("email", "password")


class CustomerSignupForm(CustomerEmailForm):
    name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    password = forms.CharField(
        strip=False,
        max_length=4096,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password_confirmation = forms.CharField(
        strip=False,
        max_length=4096,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    # Hidden from people. Only automated sign-ups fill it in.
    leave_blank = forms.CharField(
        required=False,
        label="Leave this empty",
        widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )
    field_order = ("name", "email", "password", "password_confirmation")

    def clean(self):
        data = super().clean()
        password = data.get("password")
        confirmation = data.get("password_confirmation")
        if password and confirmation and password != confirmation:
            self.add_error("password_confirmation", "Passwords must match.")
        if password:
            user = get_user_model()(email=data.get("email", ""), first_name=data.get("name", ""))
            try:
                validate_password(password, user)
            except forms.ValidationError as error:
                self.add_error("password", error)
        return data


class CustomerNameForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ("first_name", "last_name")

    def clean_first_name(self):
        name = self.cleaned_data["first_name"]
        if not name:
            raise forms.ValidationError("Enter your name.")
        return name


class CustomerAddressForm(forms.ModelForm):
    class Meta:
        model = CustomerAddress
        fields = (
            "label",
            "first_name",
            "last_name",
            "phone",
            "alternate_phone",
            "address",
            "landmark",
            "city",
            "postal_code",
            "notes",
            "is_default",
        )
        help_texts = {"label": "For example, Home or Office."}
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    phone = PhoneNumberField(required=False)
    alternate_phone = PhoneNumberField(required=False)


class CustomerPhoneForm(forms.Form):
    phone = PhoneNumberField(label="Phone number")
