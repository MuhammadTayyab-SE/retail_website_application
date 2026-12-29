from django import forms

from access.customer_phone import normalize_phone


class CheckoutForm(forms.Form):
    email = forms.EmailField(
        max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"})
    )
    phone = forms.CharField(
        max_length=30, widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"})
    )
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
    delivery_method = forms.ChoiceField(
        choices=[("delivery", "Standard")], widget=forms.RadioSelect
    )
    payment_method = forms.ChoiceField(choices=(), widget=forms.RadioSelect)
    save_address = forms.BooleanField(required=False, label="Save this address to my account")
    address_label = forms.CharField(required=False, max_length=50, label="Address label")
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, policy=None, customer=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.customer = customer
        methods = []
        if policy is None or policy.delivery_enabled:
            methods.append(("delivery", "Standard"))
        if policy and policy.pickup_enabled:
            methods.append(("pickup", "Store Pickup"))
        self.fields["delivery_method"].choices = methods
        pickup = self.is_bound and self.data.get("delivery_method") == "pickup"
        for name in ("address", "city"):
            self.fields[name].required = not pickup
        self.fields["payment_method"].choices = (
            [("cod", "Cash on delivery / pickup")]
            if policy is None or policy.cash_on_delivery
            else []
        )

    def clean(self):
        values = super().clean()
        if values.get("delivery_method") == "pickup":
            for name in ("address", "landmark", "city", "postal_code"):
                values[name] = ""
        elif self.customer and values.get("save_address") and not values.get("address_label"):
            self.add_error("address_label", "Enter a label for this saved address.")
        return values

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])
