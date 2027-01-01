from django import forms

from access.phone_fields import PhoneNumberField


class CheckoutForm(forms.Form):
    email = forms.EmailField(
        max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"})
    )
    phone = PhoneNumberField()
    first_name = forms.CharField(
        max_length=100, widget=forms.TextInput(attrs={"autocomplete": "given-name"})
    )
    last_name = forms.CharField(
        max_length=100, widget=forms.TextInput(attrs={"autocomplete": "family-name"})
    )
    address = forms.CharField(
        max_length=300, widget=forms.TextInput(attrs={"autocomplete": "address-line1"})
    )
    landmark = forms.CharField(
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={"autocomplete": "address-line2"}),
    )
    city = forms.CharField(
        max_length=100, widget=forms.TextInput(attrs={"autocomplete": "address-level2"})
    )
    postal_code = forms.CharField(
        required=False, max_length=20, widget=forms.TextInput(attrs={"autocomplete": "postal-code"})
    )
    notes = forms.CharField(
        required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 3})
    )
    billing_same_as_delivery = forms.BooleanField(required=False, initial=True)
    billing_first_name = forms.CharField(required=False, max_length=100)
    billing_last_name = forms.CharField(required=False, max_length=100)
    billing_address = forms.CharField(required=False, max_length=300)
    billing_landmark = forms.CharField(required=False, max_length=200)
    billing_city = forms.CharField(required=False, max_length=100)
    billing_postal_code = forms.CharField(required=False, max_length=20)
    delivery_method = forms.ChoiceField(
        choices=[("delivery", "Standard")], widget=forms.RadioSelect
    )
    payment_method = forms.ChoiceField(choices=(), widget=forms.RadioSelect)
    save_address = forms.BooleanField(required=False, label="Save this address to my account")
    address_label = forms.CharField(required=False, max_length=50, label="Address label")
    payment_transaction_id = forms.CharField(
        required=False,
        max_length=100,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "off",
                "placeholder": "Enter transaction ID",
                "form": "checkout-form",
            }
        ),
    )
    coupon_code = forms.CharField(required=False, max_length=40, widget=forms.HiddenInput)
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, policy=None, customer=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.customer = customer
        self.fields["billing_same_as_delivery"].widget.attrs.update(
            {"id": "id_billing_same_as_delivery"}
        )
        self.fields["billing_first_name"].widget.attrs.update(
            {"autocomplete": "billing given-name"}
        )
        self.fields["billing_last_name"].widget.attrs.update(
            {"autocomplete": "billing family-name"}
        )
        self.fields["billing_address"].widget.attrs.update(
            {"autocomplete": "billing address-line1"}
        )
        self.fields["billing_landmark"].widget.attrs.update(
            {"autocomplete": "billing address-line2"}
        )
        self.fields["billing_city"].widget.attrs.update({"autocomplete": "billing address-level2"})
        self.fields["billing_postal_code"].widget.attrs.update(
            {"autocomplete": "billing postal-code"}
        )
        methods = []
        if policy is None or policy.delivery_enabled:
            methods.append(("delivery", "Standard"))
        if policy and policy.pickup_enabled:
            methods.append(("pickup", "Store Pickup"))
        self.fields["delivery_method"].choices = methods
        pickup = self.is_bound and self.data.get("delivery_method") == "pickup"
        for name in ("address", "city"):
            self.fields[name].required = not pickup
        payments = []
        if policy is None or policy.cash_on_delivery:
            payments.append(("cod", "Cash on delivery / pickup"))
        if policy and policy.bank_transfer_available:
            payments.append(("bank_transfer", "Bank Transfer"))
        self.fields["payment_method"].choices = payments

    def clean_coupon_code(self):
        return self.cleaned_data["coupon_code"].upper()

    def clean(self):
        values = super().clean()
        if values.get("delivery_method") == "pickup":
            for name in ("address", "landmark", "city", "postal_code"):
                values[name] = ""
        elif self.customer and values.get("save_address") and not values.get("address_label"):
            self.add_error("address_label", "Enter a label for this saved address.")
        same = bool(values.get("billing_same_as_delivery"))
        billing_fields = (
            "billing_first_name",
            "billing_last_name",
            "billing_address",
            "billing_landmark",
            "billing_city",
            "billing_postal_code",
        )
        if self.is_bound and not same:
            billing_submitted = any((self.data.get(name) or "").strip() for name in billing_fields)
            has_marker = bool(self.data.get("billing_address_section"))
            if not has_marker and not billing_submitted:
                # Backward-compatible default for callers that don't know about billing fields.
                same = True
        if same:
            values["billing_first_name"] = values.get("first_name", "")
            values["billing_last_name"] = values.get("last_name", "")
            values["billing_address"] = values.get("address", "")
            values["billing_landmark"] = values.get("landmark", "")
            values["billing_city"] = values.get("city", "")
            values["billing_postal_code"] = values.get("postal_code", "")
        else:
            for name in (
                "billing_first_name",
                "billing_last_name",
                "billing_address",
                "billing_city",
            ):
                if not (values.get(name) or "").strip():
                    self.add_error(name, "This field is required.")
            for name in billing_fields:
                values[name] = (values.get(name) or "").strip()
        values["billing_same_as_delivery"] = same
        transaction_id = (values.get("payment_transaction_id") or "").strip()
        if values.get("payment_method") == "bank_transfer":
            if not transaction_id:
                self.add_error(
                    "payment_transaction_id",
                    "Enter the bank transfer transaction ID before placing your order.",
                )
            else:
                values["payment_transaction_id"] = transaction_id
        else:
            values["payment_transaction_id"] = ""
        return values
