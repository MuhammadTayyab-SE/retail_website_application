import json

from django.core.management.base import BaseCommand
from django.db.models import Count, Q

from catalog.models import InventoryBalance, Product, ProductVariant, StockMovement
from checkout.models import OrderItem


class Command(BaseCommand):
    help = "Report kilogram catalog and history records without changing them."

    def handle(self, *args, **options):
        unit = ProductVariant.Unit.KG
        products = (
            Product.objects.order_by("pk")
            .values("pk")
            .annotate(
                sku_count=Count("variants"),
                kg_count=Count("variants", filter=Q(variants__inventory_unit=unit)),
            )
            .filter(kg_count__gt=0)
        )
        balances = InventoryBalance.objects.filter(inventory_unit=unit)
        result = {
            "kg_products": products.count(),
            "kg_skus": ProductVariant.objects.filter(inventory_unit=unit).count(),
            "multiple_sku_product_ids": list(
                products.filter(sku_count__gt=1).values_list("pk", flat=True)
            ),
            "kg_balances": balances.count(),
            "archived_kg_balances": balances.filter(variant__isnull=True).count(),
            "kg_movements": StockMovement.objects.filter(inventory_unit=unit).count(),
            "kg_order_lines": OrderItem.objects.filter(inventory_unit=unit).count(),
        }
        self.stdout.write(json.dumps(result, sort_keys=True))
