from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import (
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
    URLValidator,
)
from django.db import connection, models, router, transaction
from django.db.models.functions import Coalesce, Lower, Round, Trim
from django.db.models.lookups import Exact
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from access.models import AttributedModel
from catalog.banner_placements import CATEGORY_RAIL, PLACEMENTS
from catalog.pricing import rounded_money, weight_line_amount
from catalog.schedule import ScheduledModel, live_window, window_constraint
from catalog.shop_targeting import MAX_TARGET_IDS, TARGET_ID_FIELDS
from catalog.skus import generated_sku, sku_write, validate_sku
from catalog.weights import MAX_WEIGHT_GRAMS, WeightUnit, validate_purchase_weight, weight_in_grams


def category_photo_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"categories/{uuid4().hex}.{extension}"


class CategoryQuerySet(models.QuerySet):
    def with_parent_usage(self):
        return self.annotate(
            is_used_as_parent=models.Exists(
                self.model.objects.filter(parent_id=models.OuterRef("pk"))
            )
        )

    def parents(self):
        return self.with_parent_usage().filter(
            models.Q(is_parent_category=True) | models.Q(is_used_as_parent=True)
        )

    def delete(self):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(734003004)")
            return super().delete()


class Category(AttributedModel):
    name = models.CharField(max_length=100, unique=True)
    is_parent_category = models.BooleanField(default=False, editable=False)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="children"
    )
    position = models.PositiveIntegerField(default=0, help_text="Lower numbers appear first.")
    is_active = models.BooleanField(default=True)

    photo = models.ImageField(upload_to=category_photo_path, blank=True)
    photo_x = models.PositiveSmallIntegerField(default=50, validators=[MaxValueValidator(100)])
    photo_y = models.PositiveSmallIntegerField(default=50, validators=[MaxValueValidator(100)])
    photo_zoom = models.PositiveSmallIntegerField(
        default=100,
        validators=[MinValueValidator(100), MaxValueValidator(200)],
        help_text="100 to 200 percent.",
    )

    objects = CategoryQuerySet.as_manager()

    class Meta:
        permissions = [
            ("view_parentcategory", "Can view parent categories"),
            ("add_parentcategory", "Can add parent categories"),
            ("change_parentcategory", "Can change parent categories"),
            ("delete_parentcategory", "Can delete parent categories"),
        ]
        ordering = ["position", "name", "pk"]
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(Lower(Trim("name")), name="category_name_normalized_unique"),
            models.CheckConstraint(condition=~models.Q(name=""), name="category_name_not_empty"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        if not self.name:
            raise ValidationError({"name": "Enter a category name."})
        duplicates = Category.objects.filter(name__iexact=self.name).exclude(pk=self.pk)
        if duplicates.exists():
            raise ValidationError({"name": "A category with this name already exists."})
        seen = {self.pk} if self.pk else set()
        ancestor_id = self.parent_id
        while ancestor_id is not None:
            if ancestor_id in seen:
                raise ValidationError(
                    {"parent": "A category cannot contain itself or an ancestor."}
                )
            seen.add(ancestor_id)
            ancestor_id = (
                Category.objects.filter(pk=ancestor_id).values_list("parent_id", flat=True).first()
            )

    def _has_inactive_ancestor(self):
        ancestor_id = self.parent_id
        seen = set()
        while ancestor_id is not None and ancestor_id not in seen:
            seen.add(ancestor_id)
            ancestor = (
                Category.objects.filter(pk=ancestor_id).values("parent_id", "is_active").first()
            )
            if ancestor is None:
                break
            if not ancestor["is_active"]:
                return True
            ancestor_id = ancestor["parent_id"]
        return False

    def _descendant_ids(self):
        descendants, pending = set(), {self.pk}
        while pending:
            children = set(
                Category.objects.filter(parent_id__in=pending).values_list("pk", flat=True)
            )
            children -= descendants
            descendants.update(children)
            pending = children
        return descendants

    def save(self, *args, **kwargs):
        # Serialize hierarchy validation so concurrent reparenting cannot create a cycle.
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(734003004)")
            if self.is_active and self._has_inactive_ancestor():
                self.is_active = False
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = set(kwargs["update_fields"]) | {"is_active"}
            self.full_clean()
            result = super().save(*args, **kwargs)
            if not self.is_active:
                affected_categories = {self.pk, *self._descendant_ids()}
                Category.objects.filter(pk__in=affected_categories).update(is_active=False)
                Product.objects.filter(category_id__in=affected_categories).update(is_active=False)
            return result

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(734003004)")
            return super().delete(*args, **kwargs)


@receiver(post_delete, sender=Category)
def delete_category_photo(sender, instance, using, **kwargs):
    if instance.photo:
        storage, name = instance.photo.storage, instance.photo.name
        transaction.on_commit(lambda: storage.delete(name), using=using)


def banner_image_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"banners/{uuid4().hex}.{extension}"


class HomepageNewsSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(id=1), name="homepage_news_settings_singleton"
            )
        ]

    @classmethod
    def is_enabled(cls):
        return not cls.objects.filter(pk=1, enabled=False).exists()


class HomepageNews(models.Model):
    text = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True, verbose_name="active")
    display_order = models.PositiveIntegerField(default=0, help_text="Lower numbers appear first.")

    class Meta:
        ordering = ["display_order", "pk"]
        verbose_name = "announcement"
        verbose_name_plural = "announcements"

    def __str__(self):
        return self.text


def deal_image_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"deals/{uuid4().hex}.{extension}"


class DealSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=True)
    section_heading = models.CharField(max_length=100, default="Deal Of The Week")
    navigation_label = models.CharField(max_length=100, default="Weekly Discount!")
    see_more_label = models.CharField(max_length=100, default="See More")
    vertical_banner = models.ImageField(upload_to=deal_image_path, blank=True)
    banner_destination = models.CharField(max_length=500, blank=True)
    featured_deal = models.ForeignKey(
        "Deal", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    maximum_displayed_deals = models.PositiveSmallIntegerField(default=8)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="deal_settings_singleton"),
            models.CheckConstraint(
                condition=models.Q(maximum_displayed_deals__gte=1),
                name="deal_settings_maximum_positive",
            ),
        ]

    @classmethod
    def get_settings(cls):
        settings, _ = cls.objects.get_or_create(pk=1)
        return settings

    @classmethod
    def is_enabled(cls):
        return (
            cls.objects.filter(pk=1, enabled=True).exists() or not cls.objects.filter(pk=1).exists()
        )


class StorefrontSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    store_slogan = models.CharField(
        max_length=160, blank=True, default="Made for your everyday essentials."
    )
    store_address = models.TextField(blank=True, default="")
    google_maps_url = models.URLField(
        verbose_name="Google Maps URL",
        max_length=2048,
        blank=True,
        default="",
        validators=[
            URLValidator(schemes=["https"]),
            RegexValidator(
                r"\Ahttps://(?:(?:www\.)?google\.com/maps(?=[/?#]|$)|"
                r"(?:maps\.google\.com|maps\.app\.goo\.gl)(?=[/?#]|$)|"
                r"goo\.gl/maps(?=[/?#]|$))",
                "Enter an HTTPS Google Maps link.",
                code="invalid_google_maps_url",
            ),
        ],
        help_text="Paste the share link for your store. The footer address will open this link.",
    )
    store_phone = models.CharField(max_length=40, blank=True, default="")
    facebook_url = models.URLField(
        blank=True, default="", validators=[URLValidator(schemes=["http", "https"])]
    )
    instagram_url = models.URLField(
        blank=True, default="", validators=[URLValidator(schemes=["http", "https"])]
    )
    x_url = models.URLField(
        blank=True, default="", validators=[URLValidator(schemes=["http", "https"])]
    )
    pinterest_url = models.URLField(
        blank=True, default="", validators=[URLValidator(schemes=["http", "https"])]
    )
    tiktok_url = models.URLField(
        blank=True, default="", validators=[URLValidator(schemes=["http", "https"])]
    )
    returns_and_exchanges = models.TextField(blank=True, default="")
    payment_terms = models.TextField(blank=True, default="")
    delivery_terms = models.TextField(blank=True, default="")
    payment_and_pricing = models.TextField(blank=True, default="")
    terms_of_use = models.TextField(blank=True, default="")
    privacy_policy = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "storefront settings"
        verbose_name_plural = "storefront settings"
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="storefront_settings_singleton")
        ]

    def __str__(self):
        return "Storefront details and policies"

    @classmethod
    def get_settings(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    @property
    def phone_uri(self):
        digits = "".join(character for character in self.store_phone if character.isdigit())
        return f"+{digits}" if self.store_phone.strip().startswith("+") else digits


class Deal(ScheduledModel, AttributedModel):
    class DiscountType(models.TextChoices):
        FIXED = "fixed", "Fixed bundle price"
        PERCENT = "percent", "Percentage discount"
        AMOUNT = "amount", "Fixed discount amount"

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    show_on_homepage = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)
    discount_type = models.CharField(
        max_length=7, choices=DiscountType.choices, default=DiscountType.FIXED
    )
    fixed_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    percentage_discount = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    fixed_discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    allow_additional_discounts = models.BooleanField(default=False)

    class Meta:
        ordering = ["display_order", "name", "pk"]
        constraints = [
            models.CheckConstraint(condition=~models.Q(name=""), name="deal_name_not_empty"),
            models.CheckConstraint(condition=~models.Q(slug=""), name="deal_slug_not_empty"),
            window_constraint("deal_valid_window"),
        ]

    def __str__(self):
        return self.name

    @property
    def original_total(self):
        total = Decimal("0.00")
        for item in self.items.all():
            if item.variant_id:
                total += item.original_line_total
        return rounded_money(total)

    @property
    def selling_price(self):
        original = self.original_total
        return original if self.price_error(original) else self.price_for(original)

    def price_for(self, original):
        if self.discount_type == self.DiscountType.PERCENT and self.percentage_discount is not None:
            price = original * (Decimal("100") - self.percentage_discount) / Decimal("100")
        elif (
            self.discount_type == self.DiscountType.AMOUNT
            and self.fixed_discount_amount is not None
        ):
            price = original - self.fixed_discount_amount
        elif self.discount_type == self.DiscountType.FIXED and self.fixed_price is not None:
            price = self.fixed_price
        else:
            price = original
        return rounded_money(max(Decimal("0"), price))

    @property
    def available_bundle_quantity(self):
        items = list(self.items.all())
        if len(items) < 2 or self.price_error(self.original_total):
            return 0
        available = []
        for item in items:
            try:
                item.clean()
            except ValidationError:
                return 0
            if not item.variant.is_active or not item.variant.product.is_active:
                return 0
            stock = item.variant.available_stock
            required = item.required_stock_quantity
            if required <= 0:
                return 0
            available.append(int(stock // required))
        return max(0, min(available))

    @property
    def inventory_components(self):
        components = []
        for item in self.items.select_related(
            "variant__product", "variant__inventory_balance"
        ).all():
            variant = item.variant
            if variant.product.inventory_type == Product.InventoryType.WEIGHT:
                available = variant.available_stock / Decimal("1000")
                required = item.canonical_quantity
                unit = WeightUnit.KG
            else:
                available = variant.available_stock
                required = item.canonical_quantity
                unit = (
                    WeightUnit.KG
                    if variant.inventory_unit == ProductVariant.Unit.KG
                    else ProductVariant.Unit.EACH
                )
            supports = (
                int(variant.available_stock // item.required_stock_quantity)
                if item.required_stock_quantity > 0
                else 0
            )
            components.append(
                {
                    "name": variant.product.name,
                    "sku": variant.sku,
                    "available": available,
                    "required": required,
                    "unit": unit,
                    "bundles": supports,
                }
            )
        return components

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        self.slug = self.slug.strip().lower()
        if not self.name:
            raise ValidationError({"name": "Enter a deal name."})
        if not self.slug:
            raise ValidationError({"slug": "Enter a unique slug."})
        if self.discount_type == self.DiscountType.FIXED and self.fixed_price is None:
            raise ValidationError({"fixed_price": "Enter a fixed bundle price."})
        if self.discount_type == self.DiscountType.PERCENT and self.percentage_discount is None:
            raise ValidationError({"percentage_discount": "Enter a percentage discount."})
        if self.discount_type == self.DiscountType.AMOUNT and self.fixed_discount_amount is None:
            raise ValidationError({"fixed_discount_amount": "Enter a fixed discount amount."})

    @classmethod
    def live(cls):
        return cls.objects.filter(live_window())

    @classmethod
    def storefront(cls):
        return cls.live().prefetch_related(
            "items__variant__product",
            "items__variant__inventory_balance",
            "items__variant__weight_purchase_rule",
            "photos",
        )

    def price_error(self, original):
        limits = {
            "fixed": (self.fixed_price, original),
            "amount": (self.fixed_discount_amount, original),
            "percent": (self.percentage_discount, 100),
        }
        value, maximum = limits.get(self.discount_type, (None, 0))
        if original > Decimal("9999999999.99"):
            return "The original bundle price exceeds the order item limit."
        if value is None or not 0 <= value <= maximum:
            return f"Enter a price or discount between 0 and {maximum}."

    @property
    def primary_photo(self):
        photos = list(self.photos.all())
        return next((p for p in photos if p.is_primary), photos[0] if photos else None)

    @property
    def contents(self):
        return " | ".join(
            f"{item.quantity:f} {item.unit} {item.variant.product.name} "
            f"({item.variant.label}, {item.variant.sku})"
            for item in self.items.all()
        )

    @property
    def discount_percentage(self):
        original = self.original_total
        savings = original - self.price_for(original) if not self.price_error(original) else 0
        if original and savings:
            return format(rounded_money(savings * 100 / original), "f").rstrip("0").rstrip(".")

    @property
    def savings(self):
        return self.original_total - self.selling_price


class DealItem(models.Model):
    class Unit(models.TextChoices):
        KG = "kg", "kg"
        G = "g", "g"
        EACH = "each", "Each"

    deal = models.ForeignKey(Deal, on_delete=models.CASCADE, related_name="items")
    variant = models.ForeignKey(
        "ProductVariant", on_delete=models.PROTECT, related_name="deal_items"
    )
    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    unit = models.CharField(max_length=4, choices=Unit.choices, default=Unit.EACH)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["deal", "variant"], name="deal_variant_unique"),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=Decimal("0.01")),
                name="deal_item_quantity_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.quantity is None or self.quantity <= 0:
            raise ValidationError({"quantity": "Enter a positive quantity."})
        if self.variant_id:
            if self.variant.inventory_unit == ProductVariant.Unit.EACH:
                if self.unit != self.Unit.EACH:
                    raise ValidationError({"unit": "Each SKUs must use the Each unit."})
                if self.quantity != self.quantity.to_integral_value():
                    raise ValidationError({"quantity": "Each SKUs require whole quantities."})
            else:
                if self.unit not in (self.Unit.KG, self.Unit.G):
                    raise ValidationError({"unit": "Weight SKUs must use kilograms or grams."})
                grams = weight_in_grams(self.quantity, self.unit)
                rule = getattr(self.variant, "weight_purchase_rule", None)
                if (
                    self.variant.product.inventory_type == Product.InventoryType.WEIGHT
                    and rule is None
                ):
                    raise ValidationError("Configure the SKU weight rule first.")
                if rule is None and grams % 10:
                    raise ValidationError("This SKU uses 0.01 kg increments.")
                if rule is not None:
                    validate_purchase_weight(
                        grams,
                        minimum=rule.minimum_grams,
                        increment=rule.increment_grams,
                    )

    @property
    def canonical_quantity(self):
        if self.unit == self.Unit.G:
            return (self.quantity / Decimal("1000")).quantize(Decimal("0.001"))
        return self.quantity

    @property
    def required_stock_quantity(self):
        if self.variant.product.inventory_type == Product.InventoryType.WEIGHT:
            return Decimal(self.canonical_grams)
        return self.canonical_quantity

    @property
    def canonical_grams(self):
        if self.unit == self.Unit.G:
            return weight_in_grams(self.quantity, WeightUnit.G)
        if self.unit == self.Unit.KG:
            return weight_in_grams(self.quantity, WeightUnit.KG)
        return None

    @property
    def original_line_total(self):
        if self.variant.inventory_unit == ProductVariant.Unit.KG:
            rule = getattr(self.variant, "weight_purchase_rule", None)
            pricing_unit = rule.pricing_unit if rule is not None else WeightUnit.KG
            return rounded_money(
                weight_line_amount(
                    self.variant.regular_price,
                    self.canonical_grams,
                    pricing_unit,
                )
            )
        return rounded_money(self.variant.regular_price * self.quantity)


class DealPhoto(models.Model):
    deal = models.ForeignKey(Deal, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to=deal_image_path)
    alt_text = models.CharField(max_length=220, blank=True)
    position = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "pk"]

    @property
    def primary_variant(self):
        return self


class Banner(AttributedModel):
    class Publication(models.TextChoices):
        MANUAL = "manual", "Manual"
        SCHEDULED = "scheduled", "Scheduled"

    class Targeting(models.TextChoices):
        FILTERED = "filtered", "Selected filters"
        ALL = "all", "All products"

    name = models.CharField(max_length=150)
    placement = models.CharField(
        max_length=32, choices=[(key, frame.label) for key, frame in PLACEMENTS.items()]
    )
    placement_category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="banners"
    )
    desktop_image = models.ImageField(upload_to=banner_image_path)
    mobile_image = models.ImageField(upload_to=banner_image_path, blank=True)
    alt_text = models.CharField(max_length=220)
    desktop_crop = models.JSONField(default=dict, blank=True)
    mobile_crop = models.JSONField(default=dict, blank=True)
    target_mode = models.CharField(max_length=8, choices=Targeting.choices, default=Targeting.ALL)
    target_ids = models.JSONField(default=dict, blank=True)
    sale_only = models.BooleanField(default=False)
    min_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)]
    )
    max_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)]
    )
    publication = models.CharField(
        max_length=9, choices=Publication.choices, default=Publication.MANUAL
    )
    is_active = models.BooleanField(default=False)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    priority = models.PositiveIntegerField(default=0, help_text="Higher numbers appear first.")
    display_order = models.PositiveIntegerField(default=0, help_text="Lower numbers appear first.")
    is_default = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)

    image_fields = ("desktop_image", "mobile_image")

    class Meta:
        ordering = ["placement", "placement_category_id", "-priority", "pk"]
        indexes = [
            models.Index(
                fields=["placement", "placement_category"],
                condition=models.Q(is_active=True, archived_at__isnull=True),
                name="banner_active_placement_idx",
            )
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(placement=CATEGORY_RAIL)
                | models.Q(placement_category__isnull=True),
                name="banner_fixed_without_category",
            ),
            models.CheckConstraint(
                condition=models.Q(starts_at__isnull=True)
                | models.Q(ends_at__isnull=True)
                | models.Q(ends_at__gt=models.F("starts_at")),
                name="banner_valid_window",
            ),
            models.UniqueConstraint(
                fields=["placement"],
                condition=models.Q(is_default=True, placement_category__isnull=True)
                & ~models.Q(placement=CATEGORY_RAIL),
                name="banner_one_fixed_default",
            ),
            models.UniqueConstraint(
                fields=["placement", "placement_category"],
                condition=models.Q(is_default=True, placement_category__isnull=False),
                name="banner_one_category_default",
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        errors = {}
        if self.placement == CATEGORY_RAIL:
            original = (
                Banner.objects.filter(pk=self.pk)
                .values_list("placement", "placement_category_id")
                .first()
                if self.pk
                else None
            )
            if (self.placement, self.placement_category_id) != original and not (
                self.placement_category_id
                and Category.objects.filter(
                    pk=self.placement_category_id, parent__isnull=True, is_active=True
                ).exists()
            ):
                errors["placement_category"] = "Select an active top-level category."
        elif self.placement_category_id:
            errors["placement_category"] = "Fixed placements do not take a category."
        if self.target_mode == self.Targeting.ALL:
            self.target_ids, self.sale_only, self.min_price, self.max_price = {}, False, None, None
        elif not isinstance(self.target_ids, dict) or any(
            key not in TARGET_ID_FIELDS
            or not isinstance(values, list)
            or len(values) > MAX_TARGET_IDS
            or any(type(value) is not int or not 0 < value <= 2**63 - 1 for value in values)
            for key, values in self.target_ids.items()
        ):
            errors["target_mode"] = "Enter valid catalog selections."
        else:
            self.target_ids = {
                key: sorted(set(values)) for key, values in self.target_ids.items() if values
            }
            if not any(
                (
                    self.target_ids,
                    self.sale_only,
                    self.min_price is not None,
                    self.max_price is not None,
                )
            ):
                errors["target_mode"] = "Choose a targeting filter or All products."
        if (
            isinstance(self.min_price, Decimal)
            and isinstance(self.max_price, Decimal)
            and self.min_price > self.max_price
        ):
            errors["max_price"] = "Maximum price must be at least the minimum price."
        if self.starts_at and self.ends_at and self.starts_at >= self.ends_at:
            errors["ends_at"] = "End time must be after the start time."
        for field in ("desktop_crop", "mobile_crop"):
            crop = getattr(self, field)
            if not isinstance(crop, dict) or any(
                key not in ("x", "y", "zoom")
                or type(value) is not int
                or not (100 <= value <= 200 if key == "zoom" else 0 <= value <= 100)
                for key, value in crop.items()
            ):
                errors[field] = "Use positions from 0 to 100 and zoom from 100 to 200."
        if errors:
            raise ValidationError(errors)

    def copy_inactive(self):
        with transaction.atomic():
            source = Banner.objects.select_for_update().get(pk=self.pk)
            values = {
                field.attname: getattr(source, field.attname)
                for field in Banner._meta.concrete_fields
                if field.editable and not field.primary_key
            }
            values.update(
                name=f"{source.name[:143]} (copy)",
                is_active=False,
                is_default=False,
                desktop_image=source.desktop_image.name,
                mobile_image=source.mobile_image.name,
            )
            return Banner.objects.create(**values)

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(Banner, instance=self)
        pending = [
            getattr(self, field)
            for field in self.image_fields
            if not getattr(self, field)._committed
        ]
        try:
            with transaction.atomic(using=using):
                originals = (
                    Banner.objects.using(using)
                    .select_for_update()
                    .filter(pk=self.pk)
                    .values_list(*self.image_fields)
                    .first()
                    if self.pk
                    else None
                )
                self.full_clean()
                super().save(*args, **kwargs)
                if originals:
                    fields = kwargs.get("update_fields")
                    for field, previous in zip(self.image_fields, originals, strict=True):
                        image = getattr(self, field)
                        if (
                            previous
                            and previous != image.name
                            and (fields is None or field in fields)
                        ):
                            schedule_banner_image_cleanup(image.storage, previous, using)
        except Exception:
            for image in pending:
                if image._committed:
                    image.storage.delete(image.name)
            raise


def schedule_banner_image_cleanup(storage, name, using):
    def cleanup():
        if (
            not Banner.objects.using(using)
            .filter(models.Q(desktop_image=name) | models.Q(mobile_image=name))
            .exists()
        ):
            storage.delete(name)

    transaction.on_commit(cleanup, using=using, robust=True)


@receiver(post_delete, sender=Banner)
def delete_banner_images(sender, instance, using, **kwargs):
    for field in instance.image_fields:
        image = getattr(instance, field)
        if image:
            schedule_banner_image_cleanup(image.storage, image.name, using)


def product_photo_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"products/{uuid4().hex}.{extension}"


def brand_logo_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"brands/{uuid4().hex}.{extension}"


class Brand(AttributedModel):
    name = models.CharField(max_length=100)
    logo = models.ImageField(upload_to=brand_logo_path, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]
        default_permissions = ("add", "change", "view")
        constraints = [
            models.UniqueConstraint(Lower(Trim("name")), name="brand_name_normalized_unique"),
            models.CheckConstraint(condition=~models.Q(name=""), name="brand_name_not_empty"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        if not self.name:
            raise ValidationError({"name": "Enter a brand name."})
        if Brand.objects.filter(name__iexact=self.name).exclude(pk=self.pk).exists():
            raise ValidationError({"name": "A brand with this name already exists."})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            previous = (
                Brand.objects.filter(pk=self.pk).values_list("logo", flat=True).first()
                if self.pk
                else ""
            )
            self.full_clean()
            result = super().save(*args, **kwargs)
            if (
                previous
                and previous != self.logo.name
                and (kwargs.get("update_fields") is None or "logo" in kwargs["update_fields"])
            ):
                storage = self.logo.storage
                transaction.on_commit(lambda: storage.delete(previous))
            return result


@receiver(post_delete, sender=Brand)
def delete_brand_logo(sender, instance, using, **kwargs):
    if instance.logo:
        storage, name = instance.logo.storage, instance.logo.name
        transaction.on_commit(lambda: storage.delete(name), using=using)


class ProductQuerySet(models.QuerySet):
    def with_selling_price(self):
        variants = ProductVariant.objects.filter(product_id=models.OuterRef("pk"), is_active=True)
        variants = variants.annotate(
            selling_price=models.Case(
                models.When(is_on_sale=True, then=models.F("sale_price")),
                default=models.F("regular_price"),
            )
        )
        return self.annotate(
            selling_price=models.Subquery(variants.values("selling_price")[:1]),
            display_on_sale=models.Subquery(variants.values("is_on_sale")[:1]),
        )

    def with_selling_stock(self):
        variants = ProductVariant.objects.filter(
            product_id=models.OuterRef("pk"), is_active=True
        ).annotate(
            available=models.F("inventory_balance__on_hand")
            - models.F("inventory_balance__reserved")
        )
        return self.alias(
            selling_stock=Coalesce(models.Subquery(variants.values("available")[:1]), Decimal(0))
        )

    def visible(self, *, category_ids=None):
        visible = self.filter(is_active=True, variants__is_active=True).distinct()
        if category_ids is not None:
            return visible.filter(category_id__in=category_ids)
        # Evaluate the category hierarchy without a fixed depth limit.
        parents = dict(Category.objects.values_list("pk", "parent_id"))
        inactive = set(Category.objects.filter(is_active=False).values_list("pk", flat=True))
        hidden = set()
        for category_id in parents:
            current, seen = category_id, set()
            while current is not None:
                if current in inactive or current in seen:
                    hidden.add(category_id)
                    break
                seen.add(current)
                current = parents.get(current)
        return visible.exclude(category_id__in=hidden)


class Product(AttributedModel):
    class InventoryType(models.TextChoices):
        EACH = "each", "Each"
        WEIGHT = "weight", "Weight"

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    brand = models.ForeignKey(
        Brand, on_delete=models.PROTECT, related_name="products", null=True, blank=True
    )
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField("Featured product", default=False)
    # Existing products retain their SKU unit until the legacy catalog is reconciled.
    inventory_type = models.CharField(
        max_length=6, choices=InventoryType.choices, null=True, blank=True
    )
    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ["name", "pk"]
        permissions = [("override_sku", "Can override or correct a SKU before its first order")]
        constraints = [
            models.CheckConstraint(condition=~models.Q(name=""), name="product_name_not_empty"),
            models.CheckConstraint(
                condition=models.Q(inventory_type__in=["each", "weight"])
                | models.Q(inventory_type__isnull=True),
                name="product_inventory_type_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(inventory_type="weight") | models.Q(is_active=False),
                name="product_weight_staged",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def default_variant(self):
        return next((variant for variant in self.variants.all() if variant.is_default), None)

    @property
    def display_variant(self):
        return next((variant for variant in self.variants.all() if variant.is_active), None)

    @property
    def is_effectively_active(self):
        if not self.is_active:
            return False
        if not any(variant.is_active for variant in self.variants.all()):
            return False
        category_id = self.category_id
        seen = set()
        while category_id is not None and category_id not in seen:
            seen.add(category_id)
            category = (
                Category.objects.filter(pk=category_id).values("parent_id", "is_active").first()
            )
            if category is None or not category["is_active"]:
                return False
            category_id = category["parent_id"]
        return True

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        if self.inventory_type == self.InventoryType.WEIGHT and self.is_active:
            raise ValidationError(
                {"is_active": "Weight checkout must be enabled before publication."}
            )
        if not self._state.adding:
            previous_type = (
                Product.objects.filter(pk=self.pk).values_list("inventory_type", flat=True).first()
            )
            if previous_type != self.inventory_type:
                raise ValidationError(
                    {"inventory_type": "Existing products cannot change inventory type."}
                )
        if self.brand_id:
            previous_brand = (
                Product.objects.filter(pk=self.pk).values_list("brand_id", flat=True).first()
                if self.pk
                else None
            )
            if (
                previous_brand != self.brand_id
                and not Brand.objects.filter(pk=self.brand_id, is_active=True).exists()
            ):
                raise ValidationError(
                    {"brand": "Choose an active brand, or leave the product unbranded."}
                )
        if not self.name:
            raise ValidationError({"name": "Enter a product name."})
        if self.category_id and Category.objects.parents().filter(pk=self.category_id).exists():
            raise ValidationError({"category": "Choose a category, rather than a parent category."})

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None and not kwargs["update_fields"]:
            return
        if self.is_active and self.category_id:
            category_id = self.category_id
            seen = set()
            while category_id is not None and category_id not in seen:
                seen.add(category_id)
                category = (
                    Category.objects.filter(pk=category_id).values("parent_id", "is_active").first()
                )
                if category is None or not category["is_active"]:
                    self.is_active = False
                    if kwargs.get("update_fields") is not None:
                        kwargs["update_fields"] = set(kwargs["update_fields"]) | {"is_active"}
                    break
                category_id = category["parent_id"]
        with transaction.atomic():
            creating = self._state.adding
            self.full_clean()
            result = super().save(*args, **kwargs)
            if creating:
                initial = dict(getattr(self, "_default_variant_initial", {}))
                if self.inventory_type == self.InventoryType.WEIGHT:
                    initial.setdefault("inventory_unit", ProductVariant.Unit.KG)
                variant = ProductVariant(
                    product=self,
                    is_default=True,
                    **initial,
                )
                variant._creating_product = True
                variant.save(force_insert=True)
            return result

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            # The deletion collector archives balances before removing their variants.
            type(self).objects.select_for_update().filter(pk=self.pk).exists()
            return super().delete(*args, **kwargs)


class ProductVariant(AttributedModel):
    class Unit(models.TextChoices):
        KG = "kg", "kg"
        EACH = "each", "each"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    sku = models.CharField(max_length=100, unique=True, blank=True, default="")
    is_default = models.BooleanField(default=False)
    barcode = models.CharField(max_length=100, blank=True)
    inventory_unit = models.CharField(max_length=5, choices=Unit.choices, default=Unit.EACH)
    package_content = models.CharField(max_length=100, blank=True)
    regular_price = models.DecimalField(
        "Regular price (PKR)",
        max_digits=12,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )
    cost = models.DecimalField(
        "Cost (PKR)",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    sale_price = models.DecimalField(
        "Sale price (PKR)",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    is_on_sale = models.BooleanField("Active on sale", default=False)
    description = models.TextField(
        blank=True, help_text="Leave blank to use the product description."
    )
    attributes = models.JSONField(
        default=dict,
        blank=True,
        help_text='Example: {"size": "1 litre"}. Empty means a standard variant.',
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-is_default", "sku", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["product"], condition=models.Q(is_default=True), name="variant_one_default"
            ),
            models.CheckConstraint(
                condition=models.Q(inventory_unit__in=["kg", "each"]),
                name="variant_inventory_unit_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(regular_price__gte=0, cost__gte=0, sale_price__gte=0),
                name="variant_prices_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(is_on_sale=False)
                | models.Q(sale_price__isnull=False, sale_price__lt=models.F("regular_price")),
                name="variant_active_sale_valid",
            ),
            models.UniqueConstraint(
                Lower(Trim("sku")), name="product_variant_sku_normalized_unique"
            ),
            models.CheckConstraint(
                condition=~models.Q(sku=""), name="product_variant_sku_not_empty"
            ),
        ]
        verbose_name = "product variant"

    def __str__(self):
        return f"{self.product}: {self.sku}"

    @property
    def label(self):
        return (
            self.package_content
            or " / ".join(
                f"{key.title()}: {value}" for key, value in sorted(self.attributes.items())
            )
            or "Standard"
        )

    @property
    def primary_photo(self):
        return next((photo for photo in self.photos.all() if photo.is_primary), None)

    @property
    def available_stock(self):
        balance = getattr(self, "inventory_balance", None)
        return balance.available if balance is not None else Decimal(0)

    @property
    def low_stock(self):
        balance = getattr(self, "inventory_balance", None)
        return balance is not None and balance.is_low_stock

    @property
    def stock_unit(self):
        return (
            WeightUnit.G
            if self.product.inventory_type == Product.InventoryType.WEIGHT
            else self.inventory_unit
        )

    @property
    def below_purchase_minimum(self):
        rule = getattr(self, "weight_purchase_rule", None)
        return rule is not None and 0 < self.available_stock < rule.minimum_grams

    @property
    def selling_price(self):
        return self.sale_price if self.is_on_sale else self.regular_price

    @property
    def discount_percentage(self):
        if self.is_on_sale:
            discount = (self.regular_price - self.sale_price) * 100 / self.regular_price
            return (
                format(discount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")
                .rstrip("0")
                .rstrip(".")
            )
        return None

    def clean(self):
        super().clean()
        product_type = (
            Product.objects.filter(pk=self.product_id)
            .values_list("inventory_type", flat=True)
            .first()
            if self.product_id
            else None
        )
        if product_type == Product.InventoryType.EACH and self.inventory_unit != self.Unit.EACH:
            raise ValidationError({"inventory_unit": "Each products require Each SKUs."})
        if product_type == Product.InventoryType.WEIGHT and (
            not self.is_default
            or self.inventory_unit != self.Unit.KG
            or ProductVariant.objects.filter(product_id=self.product_id)
            .exclude(pk=self.pk)
            .exists()
        ):
            raise ValidationError("A weight product must have one default weight SKU.")
        if self.is_on_sale and (
            self.sale_price is None
            or (
                isinstance(self.regular_price, Decimal)
                and isinstance(self.sale_price, Decimal)
                and self.regular_price.is_finite()
                and self.sale_price.is_finite()
                and self.sale_price >= self.regular_price
            )
        ):
            raise ValidationError(
                {"sale_price": "Enter a sale price lower than the regular price."}
            )
        if (
            self.pk
            and InventoryBalance.objects.filter(variant_id=self.pk)
            .exclude(inventory_unit=self.stock_unit)
            .exists()
        ):
            raise ValidationError(
                {"inventory_unit": "An inventory unit cannot change after stock tracking starts."}
            )
        self.sku = self.sku.strip().upper()
        if (not self.sku and not self._state.adding) or (self.sku and not self.sku.isprintable()):
            raise ValidationError({"sku": "Enter a non-empty printable SKU."})
        if (
            self.sku
            and ProductVariant.objects.filter(sku__iexact=self.sku).exclude(pk=self.pk).exists()
        ):
            raise ValidationError({"sku": "This SKU is already used in the store."})
        validate_sku(self)
        for field in ("barcode", "package_content"):
            value = getattr(self, field).strip()
            if value and not value.isprintable():
                raise ValidationError({field: "Enter printable text."})
            setattr(self, field, value)
        if (
            self.pk
            and not self.is_default
            and ProductVariant.objects.filter(pk=self.pk, is_default=True).exists()
            and not ProductVariant.objects.filter(product_id=self.product_id, is_default=True)
            .exclude(pk=self.pk)
            .exists()
        ):
            raise ValidationError({"is_default": "Choose another default variant first."})
        if not isinstance(self.attributes, dict):
            raise ValidationError(
                {"attributes": "Enter an object of attribute names and text values."}
            )
        normalized = {}
        for name, value in self.attributes.items():
            if (
                not isinstance(name, str)
                or not isinstance(value, str)
                or not name.strip()
                or not value.strip()
            ):
                raise ValidationError(
                    {"attributes": "Attribute names and values must be non-empty text."}
                )
            key = name.strip().lower()
            if key in normalized:
                raise ValidationError(
                    {"attributes": "Attribute names must be unique ignoring case and spaces."}
                )
            normalized[key] = value.strip()
        self.attributes = normalized

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None and not kwargs["update_fields"]:
            return
        with sku_write(self, kwargs.get("update_fields")):
            if self._state.adding and not self.sku.strip():
                self.sku = generated_sku()
                self._generated_sku = True
            if self.is_default and (
                kwargs.get("update_fields") is None or "is_default" in kwargs["update_fields"]
            ):
                previous_defaults = ProductVariant.objects.filter(
                    product_id=self.product_id, is_default=True
                ).exclude(pk=self.pk)
                if previous_defaults.filter(
                    product__inventory_type=Product.InventoryType.WEIGHT
                ).exists():
                    raise ValidationError("A weight product must have one default weight SKU.")
                previous_defaults.update(is_default=False)
            try:
                self.full_clean()
                return super().save(*args, **kwargs)
            finally:
                self._generated_sku = False

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            Product.objects.select_for_update().get(pk=self.product_id)
            if type(self).objects.filter(pk=self.pk, is_default=True).exists():
                raise ValidationError("Choose another default before deleting this variant.")
            return super().delete(*args, **kwargs)


class WeightPurchaseRule(models.Model):
    variant = models.OneToOneField(
        ProductVariant, on_delete=models.CASCADE, related_name="weight_purchase_rule"
    )
    pricing_unit = models.CharField(max_length=2, choices=WeightUnit.choices)
    minimum_grams = models.PositiveBigIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_WEIGHT_GRAMS)]
    )
    increment_grams = models.PositiveBigIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_WEIGHT_GRAMS)]
    )
    preset_grams = models.JSONField(default=list, blank=True)
    allow_custom_weight = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    pricing_unit__in=WeightUnit.values,
                    minimum_grams__range=(1, MAX_WEIGHT_GRAMS),
                    increment_grams__range=(1, MAX_WEIGHT_GRAMS),
                ),
                name="weight_purchase_rule_bounds",
            ),
        ]

    def __str__(self):
        return self.variant.sku

    def clean(self):
        super().clean()
        if (
            self.variant_id
            and not ProductVariant.objects.filter(
                pk=self.variant_id, product__inventory_type=Product.InventoryType.WEIGHT
            ).exists()
        ):
            raise ValidationError({"variant": "Select the default SKU of a weight product."})
        if not isinstance(self.preset_grams, list):
            raise ValidationError({"preset_grams": "Enter a list of preset weights in grams."})
        if not self.preset_grams and not self.allow_custom_weight:
            raise ValidationError({"preset_grams": "Add a preset or allow custom weights."})
        if not all(
            type(value) is int and 0 < value <= MAX_WEIGHT_GRAMS
            for value in (self.minimum_grams, self.increment_grams)
        ):
            return
        seen = set()
        for grams in self.preset_grams:
            try:
                validate_purchase_weight(
                    grams, minimum=self.minimum_grams, increment=self.increment_grams
                )
            except ValidationError as exc:
                raise ValidationError({"preset_grams": exc}) from exc
            if grams in seen:
                raise ValidationError({"preset_grams": "Preset weights must be unique."})
            seen.add(grams)
        self.preset_grams = sorted(seen)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class WeightDiscountTier(models.Model):
    class Basis(models.TextChoices):
        PERCENT = "percent", "Percentage"
        UNIT = "unit", "Fixed per pricing unit"
        LINE = "line", "Fixed per line"

    rule = models.ForeignKey(WeightPurchaseRule, on_delete=models.CASCADE, related_name="tiers")
    name = models.CharField(max_length=100)
    minimum_grams = models.PositiveBigIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_WEIGHT_GRAMS)]
    )
    basis = models.CharField(max_length=7, choices=Basis.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    is_active = models.BooleanField(default=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    priority = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-priority", "-minimum_grams", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    minimum_grams__range=(1, MAX_WEIGHT_GRAMS),
                    basis__in=["percent", "unit", "line"],
                    amount__gte=0,
                )
                & (~models.Q(basis="percent") | models.Q(amount__lte=100)),
                name="weight_tier_valid_discount",
            ),
            models.CheckConstraint(
                condition=models.Q(starts_at__isnull=True)
                | models.Q(ends_at__isnull=True)
                | models.Q(ends_at__gt=models.F("starts_at")),
                name="weight_tier_valid_window",
            ),
        ]

    def __str__(self):
        return self.name


def stock_unit_constraint(*fields):
    def matches_precision(places):
        checks = models.Q()
        for field in fields:
            checks &= models.Q(Exact(models.F(field), Round(models.F(field), precision=places)))
        return checks

    return (models.Q(inventory_unit=ProductVariant.Unit.KG) & matches_precision(2)) | (
        models.Q(inventory_unit__in=[ProductVariant.Unit.EACH, WeightUnit.G]) & matches_precision(0)
    )


def stock_bounds(*fields):
    legacy = models.Q()
    weight = models.Q()
    for field in fields:
        legacy &= models.Q(**{f"{field}__range": (0, Decimal("9999999999.99"))})
        weight &= models.Q(**{f"{field}__range": (0, MAX_WEIGHT_GRAMS)})
    return (models.Q(inventory_unit=WeightUnit.G) & weight) | (
        ~models.Q(inventory_unit=WeightUnit.G) & legacy
    )


class InventoryBalance(models.Model):
    variant = models.OneToOneField(
        ProductVariant, null=True, on_delete=models.SET_NULL, related_name="inventory_balance"
    )
    variant_key = models.PositiveBigIntegerField(unique=True)
    product_key = models.PositiveBigIntegerField()
    product_name = models.CharField(max_length=200)
    variant_label = models.TextField()
    sku = models.CharField(max_length=100)
    inventory_unit = models.CharField(
        max_length=5, choices=[*ProductVariant.Unit.choices, (WeightUnit.G, "g")]
    )
    on_hand = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    reserved = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    low_stock_threshold = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    class Meta:
        permissions = [("adjust_variant_stock", "Can make manual variant stock adjustments")]
        constraints = [
            models.CheckConstraint(
                condition=stock_bounds("on_hand", "low_stock_threshold")
                & models.Q(reserved__range=(0, models.F("on_hand"))),
                name="inventory_balance_bounds",
            ),
            models.CheckConstraint(
                condition=models.Q(variant__isnull=True)
                | models.Q(variant=models.F("variant_key")),
                name="inventory_balance_variant_identity",
            ),
            models.CheckConstraint(
                condition=stock_unit_constraint("on_hand", "reserved", "low_stock_threshold"),
                name="inventory_balance_unit_precision",
            ),
        ]

    @property
    def available(self):
        return self.on_hand - self.reserved

    @property
    def is_low_stock(self):
        return self.available <= self.low_stock_threshold


class StockMovementQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionDenied("Stock movement history cannot be changed.")

    def delete(self):
        raise PermissionDenied("Stock movement history cannot be deleted.")


class StockMovement(models.Model):
    class Kind(models.TextChoices):
        OPENING = "opening", "Opening stock"
        ADJUSTMENT = "adjustment", "Adjustment"
        SET = "set", "Set stock"
        ORDER = "order", "Order deduction"
        RESTOCK = "restock", "Order restock"

    variant_key = models.PositiveBigIntegerField()
    product_key = models.PositiveBigIntegerField()
    product_name = models.CharField(max_length=200)
    variant_label = models.TextField()
    sku = models.CharField(max_length=100)
    inventory_unit = models.CharField(
        max_length=5, choices=[*ProductVariant.Unit.choices, (WeightUnit.G, "g")]
    )
    operation_key = models.CharField(max_length=128, unique=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    before = models.DecimalField(max_digits=15, decimal_places=2)
    after = models.DecimalField(max_digits=15, decimal_places=2)
    reason = models.CharField(max_length=255)
    actor_id = models.PositiveBigIntegerField(null=True)
    actor_name = models.CharField(max_length=150, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)
    objects = StockMovementQuerySet.as_manager()

    class Meta:
        ordering = ["-occurred_at", "-pk"]
        indexes = [
            models.Index(fields=["variant_key", "-occurred_at"], name="stock_movement_history")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["variant_key"],
                condition=models.Q(kind="opening"),
                name="stock_movement_one_opening",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind="opening", before=0, amount__gte=0)
                    | (models.Q(kind="adjustment", actor_id__isnull=False) & ~models.Q(amount=0))
                    | models.Q(kind="set", actor_id__isnull=False, inventory_unit=WeightUnit.G)
                    | models.Q(kind="order", amount__lt=0)
                    | models.Q(kind="restock", amount__gt=0)
                ),
                name="stock_movement_kind_sign",
            ),
            models.CheckConstraint(
                condition=stock_bounds("before", "after")
                & models.Q(after=models.F("before") + models.F("amount")),
                name="stock_movement_reconciles",
            ),
            models.CheckConstraint(
                condition=stock_unit_constraint("amount", "before", "after"),
                name="stock_movement_unit_precision",
            ),
            models.CheckConstraint(
                condition=~models.Q(operation_key="") & ~models.Q(reason=""),
                name="stock_movement_has_reason_and_key",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get("update_fields"):
            raise PermissionDenied("Stock movement history cannot be changed.")
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Stock movement history cannot be deleted.")


class SkuIdentifierQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionDenied("Issued SKUs cannot be deleted or reused.")

    def update(self, **kwargs):
        # Django's deletion collector clears live owners; snapshots remain permanent.
        if not kwargs or any(
            key not in {"product", "variant"} or value is not None for key, value in kwargs.items()
        ):
            raise PermissionDenied("Issued SKU history cannot be changed.")
        return super().update(**kwargs)


class SkuIdentifier(models.Model):
    code = models.CharField(max_length=200, unique=True)
    product = models.ForeignKey(
        Product, null=True, on_delete=models.SET_NULL, related_name="sku_identifiers"
    )
    variant = models.ForeignKey(
        ProductVariant, null=True, on_delete=models.SET_NULL, related_name="sku_identifiers"
    )
    product_key = models.PositiveBigIntegerField(null=True)
    variant_key = models.PositiveBigIntegerField(null=True)
    issued_at = models.DateTimeField(default=timezone.now)
    actor_id = models.PositiveBigIntegerField(null=True)
    actor_name = models.CharField(max_length=150, blank=True)
    source = models.CharField(max_length=16, default="legacy")
    ordered_at = models.DateTimeField(null=True)
    objects = SkuIdentifierQuerySet.as_manager()

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(condition=~models.Q(code=""), name="sku_identifier_not_empty"),
            models.CheckConstraint(
                condition=models.Q(code=Lower(Trim("code"))), name="sku_identifier_normalized"
            ),
        ]

    def save(self, *args, **kwargs):
        raise PermissionDenied("Use the SKU assignment path; issued history is permanent.")

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Issued SKUs cannot be deleted or reused.")


class ProductPhotoQuerySet(models.QuerySet):
    def delete(self):
        with transaction.atomic():
            list(
                ProductVariant.objects.select_for_update()
                .filter(pk__in=self.values("variant_id"))
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            return super().delete()


class ProductPhoto(AttributedModel):
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    image = models.ImageField(upload_to=product_photo_path)
    alt_text = models.CharField(max_length=200, blank=True)
    position = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    objects = ProductPhotoQuerySet.as_manager()

    class Meta:
        ordering = ["position", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["variant"],
                condition=models.Q(is_primary=True),
                name="variant_one_primary_photo",
            )
        ]

    def __str__(self):
        return self.alt_text or f"Photo for {self.variant}"

    def clean(self):
        super().clean()
        if (
            self.pk
            and type(self).objects.filter(pk=self.pk).exclude(variant_id=self.variant_id).exists()
        ):
            raise ValidationError(
                {"variant": "A saved photo cannot be transferred to another variant."}
            )

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None and not kwargs["update_fields"]:
            return
        with transaction.atomic():
            ProductVariant.objects.select_for_update().get(pk=self.variant_id)
            previous = type(self).objects.filter(pk=self.pk).values_list("image", flat=True).first()
            if (
                self.pk
                and kwargs.get("update_fields") is not None
                and "is_primary" not in kwargs["update_fields"]
            ):
                self.is_primary = type(self).objects.get(pk=self.pk).is_primary
            others = type(self).objects.filter(variant_id=self.variant_id).exclude(pk=self.pk)
            if self.is_primary:
                others.update(is_primary=False)
            elif not others.filter(is_primary=True).exists():
                replacement = others.order_by("position", "pk").first()
                if replacement:
                    type(self).objects.filter(pk=self.pk).update(is_primary=False)
                    type(self).objects.filter(pk=replacement.pk).update(is_primary=True)
                else:
                    self.is_primary = True
                    if kwargs.get("update_fields") is not None:
                        kwargs["update_fields"] = set(kwargs["update_fields"]) | {"is_primary"}
            self.full_clean()
            result = super().save(*args, **kwargs)
            if (
                previous
                and previous != self.image.name
                and (kwargs.get("update_fields") is None or "image" in kwargs["update_fields"])
            ):
                storage = self.image.storage
                transaction.on_commit(lambda: storage.delete(previous))
            return result

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            ProductVariant.objects.select_for_update().get(pk=self.variant_id)
            return super().delete(*args, **kwargs)


@receiver(post_delete, sender=ProductPhoto)
def delete_product_photo(sender, instance, using, **kwargs):
    remaining = ProductPhoto.objects.using(using).filter(variant_id=instance.variant_id)
    if remaining.exists() and not remaining.filter(is_primary=True).exists():
        first = remaining.order_by("position", "pk").first()
        remaining.filter(pk=first.pk).update(is_primary=True)
    if instance.image:
        storage, name = instance.image.storage, instance.image.name
        transaction.on_commit(lambda: storage.delete(name), using=using)
