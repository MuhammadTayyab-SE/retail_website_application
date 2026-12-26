from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from access.customer_auth import normalize_email
from access.customer_phone import normalize_phone
from access.models import CustomerAddress


class CustomerEmailForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "email"}))

    def clean_email(self):
        return normalize_email(self.cleaned_data["email"])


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

    phone = forms.CharField(
        required=False,
        max_length=30,
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
    )
    alternate_phone = forms.CharField(
        required=False,
        max_length=30,
        widget=forms.TextInput(attrs={"type": "tel"}),
    )

    def clean_phone(self):
        value = self.cleaned_data["phone"]
        return normalize_phone(value) if value else ""

    def clean_alternate_phone(self):
        value = self.cleaned_data["alternate_phone"]
        return normalize_phone(value) if value else ""


class CustomerPhoneForm(forms.Form):
    phone = forms.CharField(max_length=30, widget=forms.TextInput(attrs={"type": "tel"}))
    channel = forms.ChoiceField(required=False)
    code = forms.CharField(
        required=False,
        max_length=6,
        label="Verification code",
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}),
    )

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])
