# Generated for the Deal of the Week feature.

from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import catalog.models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0027_reconcile_kg_and_gram_stock"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Deal",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("created_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("updated_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("name", models.CharField(max_length=200)),
                ("slug", models.SlugField(max_length=220, unique=True)),
                ("description", models.TextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("show_on_homepage", models.BooleanField(default=True)),
                ("display_order", models.PositiveIntegerField(default=0)),
                (
                    "discount_type",
                    models.CharField(
                        choices=[
                            ("fixed", "Fixed bundle price"),
                            ("percent", "Percentage discount"),
                            ("amount", "Fixed discount amount"),
                        ],
                        default="fixed",
                        max_length=7,
                    ),
                ),
                (
                    "fixed_price",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=12,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(0)],
                    ),
                ),
                (
                    "percentage_discount",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=5,
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                    ),
                ),
                (
                    "fixed_discount_amount",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=12,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(0)],
                    ),
                ),
                ("allow_additional_discounts", models.BooleanField(default=False)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="%(app_label)s_%(class)s_created",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="%(app_label)s_%(class)s_updated",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["display_order", "name", "pk"]},
        ),
        migrations.CreateModel(
            name="DealSettings",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("enabled", models.BooleanField(default=True)),
                ("section_heading", models.CharField(default="Deal Of The Week", max_length=100)),
                ("navigation_label", models.CharField(default="Weekly Discount!", max_length=100)),
                ("see_more_label", models.CharField(default="See More", max_length=100)),
                (
                    "vertical_banner",
                    models.ImageField(blank=True, upload_to=catalog.models.deal_image_path),
                ),
                ("banner_destination", models.CharField(blank=True, max_length=500)),
                ("maximum_displayed_deals", models.PositiveSmallIntegerField(default=8)),
                (
                    "featured_deal",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="catalog.deal",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="DealPhoto",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("image", models.ImageField(upload_to=catalog.models.deal_image_path)),
                ("alt_text", models.CharField(blank=True, max_length=220)),
                ("position", models.PositiveIntegerField(default=0)),
                ("is_primary", models.BooleanField(default=False)),
                (
                    "deal",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="photos",
                        to="catalog.deal",
                    ),
                ),
            ],
            options={"ordering": ["position", "pk"]},
        ),
        migrations.CreateModel(
            name="DealItem",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "quantity",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("1"),
                        max_digits=12,
                        validators=[django.core.validators.MinValueValidator(Decimal("0.01"))],
                    ),
                ),
                ("position", models.PositiveIntegerField(default=0)),
                (
                    "deal",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="items",
                        to="catalog.deal",
                    ),
                ),
                (
                    "variant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="deal_items",
                        to="catalog.productvariant",
                    ),
                ),
            ],
            options={"ordering": ["position", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="deal",
            constraint=models.CheckConstraint(
                condition=~models.Q(name=""), name="deal_name_not_empty"
            ),
        ),
        migrations.AddConstraint(
            model_name="deal",
            constraint=models.CheckConstraint(
                condition=~models.Q(slug=""), name="deal_slug_not_empty"
            ),
        ),
        migrations.AddConstraint(
            model_name="dealitem",
            constraint=models.UniqueConstraint(
                fields=("deal", "variant"), name="deal_variant_unique"
            ),
        ),
        migrations.AddConstraint(
            model_name="dealitem",
            constraint=models.CheckConstraint(
                condition=models.Q(quantity__gte=Decimal("0.01")),
                name="deal_item_quantity_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="dealsettings",
            constraint=models.CheckConstraint(
                condition=models.Q(id=1), name="deal_settings_singleton"
            ),
        ),
        migrations.AddConstraint(
            model_name="dealsettings",
            constraint=models.CheckConstraint(
                condition=models.Q(maximum_displayed_deals__gte=1),
                name="deal_settings_maximum_positive",
            ),
        ),
    ]
