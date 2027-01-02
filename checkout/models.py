import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models.functions import Lower, Round, Upper
from django.db.models.lookups import Exact
from django.utils import timezone

from access.models import AttributedModel
from catalog.inventory import quantity_text
from catalog.models import ProductVariant
from catalog.schedule import ScheduledModel, window_constraint


class DeliveryPolicy(models.Model):
    """Retailer-local checkout rules managed from admin Order settings."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    delivery_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    free_delivery_threshold = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    minimum_order = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    delivery_enabled = models.BooleanField(default=True)
    pickup_enabled = models.BooleanField(default=False)
    pickup_fee = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    pickup_minimum_order = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    allowed_cities = models.JSONField(default=list, blank=True)
    origin_latitude = models.DecimalField(
        max_digits=18,
        decimal_places=15,
        null=True,
        blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    origin_longitude = models.DecimalField(
        max_digits=18,
        decimal_places=15,
        null=True,
        blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    delivery_radius_km = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    distance_verification = models.CharField(
        max_length=16,
        default="manual",
        choices=[("manual", "Manual distance review"), ("routing", "Routing provider")],
    )
    cash_on_delivery = models.BooleanField(default=True)
    bank_transfer_enabled = models.BooleanField(default=False)
    bank_name = models.CharField(max_length=120, blank=True, default="")
    bank_account_title = models.CharField(max_length=150, blank=True, default="")
    bank_account_number = models.CharField(max_length=100, blank=True, default="")
    bank_iban = models.CharField(max_length=100, blank=True, default="")
    bank_instructions = models.TextField(max_length=1000, blank=True, default="")
    return_address = models.TextField(max_length=1000, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def bank_transfer_configured(self):
        return bool(
            self.bank_name.strip()
            and self.bank_account_title.strip()
            and self.bank_account_number.strip()
        )

    @property
    def bank_transfer_available(self):
        return self.bank_transfer_enabled and self.bank_transfer_configured

    def clean(self):
        super().clean()
        if self.bank_transfer_enabled:
            errors = {}
            for name, message in (
                ("bank_name", "Enter the bank name before enabling bank transfer."),
                ("bank_account_title", "Enter the account title before enabling bank transfer."),
                ("bank_account_number", "Enter the account number before enabling bank transfer."),
            ):
                if not str(getattr(self, name) or "").strip():
                    errors[name] = message
            if errors:
                raise ValidationError(errors)
        if (
            self.enabled
            and self.delivery_radius_km is not None
            and self.distance_verification != "manual"
        ):
            raise ValidationError(
                "A routing provider is not configured. Use manual review or keep checkout disabled."
            )
        if (
            self.enabled
            and self.delivery_radius_km is not None
            and (self.origin_latitude is None or self.origin_longitude is None)
        ):
            raise ValidationError(
                "Set the store's delivery origin before enabling a delivery radius."
            )
        if not isinstance(self.allowed_cities, list) or any(
            not isinstance(city, str) or not city.strip() or len(city) > 100
            for city in self.allowed_cities
        ):
            raise ValidationError(
                {"allowed_cities": "Use a list of city names, or [] for unrestricted delivery."}
            )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(pk=1), name="checkout_single_policy"),
            models.CheckConstraint(
                condition=models.Q(
                    delivery_fee__gte=0, minimum_order__gte=0, tax_rate__gte=0, tax_rate__lte=100
                ),
                name="checkout_policy_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(free_delivery_threshold__isnull=True)
                | models.Q(free_delivery_threshold__gte=0),
                name="checkout_free_threshold_nonnegative",
            ),
        ]


class Coupon(ScheduledModel, AttributedModel):
    code = models.CharField(
        max_length=40,
        unique=True,
        validators=[
            RegexValidator(
                r"^[A-Za-z0-9_-]+\Z", "Use only letters, numbers, hyphens and underscores."
            )
        ],
        help_text="Shoppers type this at checkout, in capital or small letters.",
        error_messages={"unique": "A coupon with this code already exists."},
    )
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=500, blank=True, default="")
    discount_percent = models.DecimalField(
        "percentage off",
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(100)],
        help_text="Taken off the items, not the delivery or pickup fee.",
    )
    is_active = models.BooleanField(
        "active", default=True, help_text="Shoppers can only use active coupons."
    )
    usage_limit = models.PositiveIntegerField(
        "total uses allowed",
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="How many orders can use this coupon in total. Leave blank for no limit.",
    )
    customer_limit = models.PositiveIntegerField(
        "uses per customer",
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="How many orders each customer can use it on. Leave blank for no limit.",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(code=Upper("code")), name="checkout_coupon_code_uppercase"
            ),
            models.CheckConstraint(
                condition=models.Q(discount_percent__gt=0, discount_percent__lte=100),
                name="checkout_coupon_percent_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(usage_limit__gte=1) & models.Q(customer_limit__gte=1),
                name="checkout_coupon_limits_positive",
            ),
            window_constraint("checkout_coupon_valid_window"),
        ]

    def __str__(self):
        return self.code

    @property
    def percent_label(self):
        return f"{quantity_text(self.discount_percent)}%"


class OrderQuerySet(models.QuerySet):
    def with_coupon(self):
        return self.exclude(coupon_snapshot={})

    def coupon_uses(self):
        """Orders that count towards a coupon's limits. Cancelling gives the use back."""
        return self.with_coupon().exclude(status__in=["cancelled", "rejected"])


class Order(models.Model):
    objects = OrderQuerySet.as_manager()

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    idempotency_key = models.UUIDField(unique=True)
    request_fingerprint = models.CharField(max_length=64)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    browser_owner = models.UUIDField()
    contact = models.JSONField()
    address = models.JSONField()
    billing_address = models.JSONField(default=dict, blank=True)
    payment_method = models.CharField(max_length=24)
    payment_transaction_id = models.CharField(max_length=100, blank=True, default="")
    delivery_method = models.CharField(
        max_length=16,
        default="delivery",
        choices=[("delivery", "Standard"), ("pickup", "Store Pickup")],
    )
    payment_status = models.CharField(max_length=24, default="unpaid")
    status = models.CharField(max_length=24, default="placed")
    subtotal = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0"))
    # Database defaults let checkouts without this field keep placing orders on a shared database.
    coupon_discount = models.DecimalField(
        max_digits=16, decimal_places=2, default=Decimal("0"), db_default=Decimal("0")
    )
    # A copy of the coupon as it was used, so later edits or deletion never change the order.
    coupon_snapshot = models.JSONField(default=dict, db_default={}, blank=True)
    delivery_fee = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0"))
    tax = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0"))
    total = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0"))
    policy_snapshot = models.JSONField(default=dict)
    shipping_details = models.JSONField(default=dict, blank=True)
    shipping_updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    @property
    def needs_distance_review(self):
        return self.status == "delivery_review" or (
            self.status == "placed"
            and self.delivery_method == "delivery"
            and self.policy_snapshot.get("delivery_radius_km") is not None
            and self.policy_snapshot.get("distance_verification") == "manual"
        )

    @property
    def coupon_label(self):
        coupon = self.coupon_snapshot
        return f"{coupon['code']} ({coupon['percent']}% off)" if coupon else ""

    @property
    def number(self):
        return f"SHR-{self.public_id.hex[:12].upper()}"


class OrderAccessChallenge(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(Order, on_delete=models.CASCADE)
    claimant = models.ForeignKey(
        "access.CustomerProfile", null=True, blank=True, on_delete=models.CASCADE
    )
    contact_key = models.CharField(max_length=64)
    available_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        default_permissions = ()


class CustomerCart(models.Model):
    customer = models.OneToOneField(
        "access.CustomerProfile", on_delete=models.CASCADE, related_name="cart"
    )
    items = models.JSONField(default=list)
    version = models.PositiveBigIntegerField(default=0)

    class Meta:
        default_permissions = ()


class CartTransfer(models.Model):
    token = models.UUIDField()
    cart = models.ForeignKey(CustomerCart, on_delete=models.CASCADE)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=("cart", "token"), name="checkout_cart_transfer_once"),
        ]


class CustomerShoppingList(models.Model):
    customer = models.ForeignKey(
        "access.CustomerProfile", on_delete=models.CASCADE, related_name="shopping_lists"
    )
    name = models.CharField(max_length=80)
    is_wishlist = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ("-is_wishlist", "name", "pk")
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=("customer",),
                condition=models.Q(is_wishlist=True),
                name="checkout_one_wishlist_per_customer",
            ),
            models.UniqueConstraint(
                "customer",
                Lower("name"),
                condition=models.Q(is_wishlist=False),
                name="checkout_customer_list_name_unique",
            ),
        ]


class ShoppingListItem(models.Model):
    shopping_list = models.ForeignKey(
        CustomerShoppingList, on_delete=models.CASCADE, related_name="items"
    )
    product = models.ForeignKey("catalog.Product", on_delete=models.CASCADE)
    variant = models.ForeignKey(
        "catalog.ProductVariant", null=True, blank=True, on_delete=models.CASCADE
    )
    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        ordering = ("pk",)
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=("shopping_list", "product"),
                condition=models.Q(variant__isnull=True),
                name="checkout_list_unique_product",
            ),
            models.UniqueConstraint(
                fields=("shopping_list", "variant"),
                condition=models.Q(variant__isnull=False),
                name="checkout_list_unique_variant",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(variant__isnull=True, quantity__isnull=True)
                    | models.Q(
                        variant__isnull=False, quantity__gte=Decimal("0.01"), quantity__isnull=False
                    )
                ),
                name="checkout_list_item_quantity_valid",
            ),
        ]


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("catalog.Product", null=True, on_delete=models.SET_NULL)
    variant = models.ForeignKey(
        "catalog.ProductVariant", null=True, blank=True, on_delete=models.SET_NULL
    )
    name = models.CharField(max_length=400)
    sku = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    quantity = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    inventory_unit = models.CharField(
        max_length=5, default="", blank=True, choices=ProductVariant.Unit.choices
    )
    regular_price = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=16, decimal_places=2)
    deal_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    quantity__range=(Decimal("0.01"), 2147483647),
                    regular_price__gte=0,
                    unit_price__gte=0,
                    line_total__gte=0,
                ),
                name="checkout_order_item_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(inventory_unit="kg")
                    & models.Q(
                        Exact(models.F("quantity"), Round(models.F("quantity"), precision=2))
                    )
                )
                | (
                    models.Q(inventory_unit__in=["", "each"])
                    & models.Q(
                        Exact(models.F("quantity"), Round(models.F("quantity"), precision=0))
                    )
                ),
                name="checkout_order_item_unit_precision",
            ),
        ]

    @property
    def quantity_label(self):
        label = quantity_text(self.quantity)
        return f"{label} kg" if self.inventory_unit == ProductVariant.Unit.KG else label


def order_quantity_summary(items):
    pieces = sum(item.quantity for item in items if item.inventory_unit != ProductVariant.Unit.KG)
    weight = sum(item.quantity for item in items if item.inventory_unit == ProductVariant.Unit.KG)
    count = f"{quantity_text(pieces)} {'item' if pieces == 1 else 'items'}"
    if not weight:
        return count
    weight_label = f"{quantity_text(weight)} kg"
    return f"{count} + {weight_label}" if pieces else weight_label
