import uuid
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TransactionTestCase

from checkout.models import OrderItem, order_quantity_summary
from checkout.services import CheckoutError, cart_quantities, rounded_money


class ExactQuantityTests(SimpleTestCase):
    def test_serialized_quantities_are_bounded_and_exact(self):
        key = "live-11:4"
        amounts, fractional, deals = cart_quantities(
            [
                {"id": key, "quantity": "0.1"},
                {"id": key, "quantity": "0.23"},
                {"id": key, "quantity": "1.20"},
            ]
        )
        self.assertEqual(amounts[(11, 4)], Decimal("1.53"))
        self.assertEqual(fractional, {(11, 4)})
        self.assertFalse(deals)
        for invalid in ["0.005", "1e309", "NaN", "Infinity", True, "2147483647.1"]:
            with self.subTest(invalid=invalid), self.assertRaises(CheckoutError):
                cart_quantities([{"id": key, "quantity": invalid}])

    def test_line_money_and_quantity_labels_are_consistent(self):
        self.assertEqual(rounded_money(Decimal("10.05") * Decimal("0.3")), Decimal("3.02"))
        historical = OrderItem(quantity=Decimal("2"), inventory_unit="")
        weight = OrderItem(quantity=Decimal("1.20"), inventory_unit="kg")
        self.assertEqual(historical.quantity_label, "2")
        self.assertEqual(weight.quantity_label, "1.2 kg")
        self.assertEqual(order_quantity_summary([historical, weight]), "2 items + 1.2 kg")


class HistoricalOrderQuantityMigrationTests(TransactionTestCase):
    before = [("checkout", "0003_delivery_label_settings")]
    after = [("checkout", "0006_orderitem_deal_snapshot")]

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_forward_migration_keeps_existing_quantity_and_snapshot_data(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old_apps = executor.loader.project_state(self.before).apps
        order = old_apps.get_model("checkout", "Order").objects.create(
            idempotency_key=uuid.uuid4(),
            browser_owner=uuid.uuid4(),
            contact={},
            address={},
            payment_method="cod",
        )
        old = old_apps.get_model("checkout", "OrderItem").objects.create(
            order=order,
            name="Saved item",
            sku="SAVED-SKU",
            quantity=3,
            regular_price="10",
            unit_price="8.50",
            line_total="25.50",
        )
        MigrationExecutor(connection).migrate(self.after)
        line = OrderItem.objects.get(pk=old.pk)
        self.assertEqual(line.deal_snapshot, {})
        self.assertEqual(
            (line.quantity, line.quantity_label, line.inventory_unit), (Decimal("3"), "3", "")
        )
        self.assertEqual(
            (line.name, line.sku, line.line_total), ("Saved item", "SAVED-SKU", Decimal("25.50"))
        )
