from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from access.models import Role, WorkerProfile
from catalog.inventory import record_stock_movement, set_stock_threshold, stock_quantity
from catalog.models import Category, InventoryBalance, Product, ProductVariant, StockMovement
from tests.catalog_fixtures import create_product


class StockQuantityTests(SimpleTestCase):
    def test_quantity_accepts_exact_unit_increments(self):
        self.assertEqual(stock_quantity("1.30", "kg"), Decimal("1.3"))
        self.assertEqual(stock_quantity("0.05", "kg"), Decimal("0.05"))
        self.assertEqual(stock_quantity("-2", "each"), Decimal("-2"))
        self.assertEqual(stock_quantity("0", "kg"), Decimal("0.0"))
        for amount, unit in [
            ("0.005", "kg"),
            ("2.1", "each"),
            ("NaN", "each"),
            ("Infinity", "kg"),
            ("1e100", "each"),
            ("", "kg"),
            (True, "each"),
            (1.1, "kg"),
        ]:
            with self.subTest(amount=amount, unit=unit), self.assertRaises(ValidationError):
                stock_quantity(amount, unit)


class StockMovementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.product = create_product(
            name="Apples",
            category=Category.objects.create(name="Produce"),
            unit="kg",
            package_content="Loose apples",
        )
        cls.variant = cls.product.default_variant
        cls.clerk = get_user_model().objects.create_user(username="stock-clerk")
        cls.adjuster = get_user_model().objects.create_user(
            username="stock-adjuster", is_staff=True
        )
        role = Role.objects.create(name="Stock adjuster")
        role.permissions.add(
            Permission.objects.get(
                codename="adjust_variant_stock", content_type__app_label="catalog"
            )
        )
        WorkerProfile.objects.create(user=cls.adjuster, role=role)

    def move(self, kind, amount, key, *, actor=None, reason="Stock test"):
        movement, _created = record_stock_movement(
            self.variant, kind=kind, amount=amount, operation_key=key, actor=actor, reason=reason
        )
        return movement

    def test_opening_and_threshold_can_save_atomically(self):
        with transaction.atomic():
            opening = self.move(StockMovement.Kind.OPENING, "2.5", "open")
            balance = set_stock_threshold(self.variant, "2.4")
        self.assertEqual(opening.before, Decimal("0"))
        self.assertEqual(opening.after, Decimal("2.5"))
        self.assertEqual(balance.available, Decimal("2.5"))
        self.assertEqual(balance.reserved, Decimal("0"))
        self.assertFalse(balance.is_low_stock)
        self.move(StockMovement.Kind.ORDER, "-0.2", "order")
        balance.refresh_from_db()
        self.assertEqual(balance.available, Decimal("2.3"))
        self.assertTrue(balance.is_low_stock)

    def test_opening_and_adjustments_are_once_only(self):
        opening = self.move(StockMovement.Kind.OPENING, "2.5", "open")
        repeated = self.move(StockMovement.Kind.OPENING, "2.50", "open")
        self.assertEqual(opening.pk, repeated.pk)
        with self.assertRaises(ValidationError):
            self.move(StockMovement.Kind.OPENING, "2.5", "new-open")
        with self.assertRaises(ValidationError):
            self.move(StockMovement.Kind.OPENING, "3", "open")
        adjusted = self.move(StockMovement.Kind.ADJUSTMENT, "-0.5", "adjust", actor=self.adjuster)
        repeated = self.move(StockMovement.Kind.ADJUSTMENT, "-0.50", "adjust", actor=self.adjuster)
        self.assertEqual(adjusted.pk, repeated.pk)
        self.assertEqual(adjusted.reason, "Stock test")
        self.assertEqual(adjusted.actor_id, self.adjuster.pk)
        self.assertEqual(adjusted.actor_name, self.adjuster.username)
        self.assertEqual(InventoryBalance.objects.get(variant=self.variant).on_hand, Decimal("2"))
        self.assertEqual(StockMovement.objects.count(), 2)

    def test_invalid_and_unauthorized_movements_leave_balance_unchanged(self):
        self.move(StockMovement.Kind.OPENING, "1.2", "open")
        with self.assertRaises(PermissionDenied):
            self.move(StockMovement.Kind.ADJUSTMENT, "1", "not-authorized", actor=self.clerk)
        with self.assertRaises(ValidationError):
            self.move(
                StockMovement.Kind.ADJUSTMENT, "1", "no-reason", actor=self.adjuster, reason=" "
            )
        for amount in ["0", "0.1", "-0.005", "-1.3"]:
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                self.move(StockMovement.Kind.ORDER, amount, "bad-order")
        self.assertEqual(StockMovement.objects.count(), 1)
        self.assertEqual(InventoryBalance.objects.get(variant=self.variant).on_hand, Decimal("1.2"))

    def test_a_failed_outer_transaction_rolls_back_balance_and_movement(self):
        with self.assertRaisesMessage(RuntimeError, "rollback"), transaction.atomic():
            self.move(StockMovement.Kind.OPENING, "2.5", "open")
            raise RuntimeError("rollback")
        self.assertFalse(StockMovement.objects.exists())
        self.assertFalse(InventoryBalance.objects.exists())

    def test_history_and_balance_are_retained_after_deletion(self):
        movement = self.move(StockMovement.Kind.OPENING, "1.2", "open")
        variant_key = self.variant.pk
        original_sku = self.variant.sku
        self.product.name = "Renamed apples"
        self.product.save()
        self.move(StockMovement.Kind.ORDER, "-0.2", "deduct")
        self.product.delete()

        balance = InventoryBalance.objects.get(variant_key=variant_key)
        self.assertIsNone(balance.variant_id)
        self.assertEqual(balance.product_name, "Renamed apples")
        self.assertEqual(balance.variant_label, "Loose apples")
        self.assertEqual(balance.on_hand, Decimal("1.0"))
        movement.refresh_from_db()
        self.assertEqual(movement.sku, original_sku)
        self.assertEqual(movement.inventory_unit, "kg")
        self.assertEqual(movement.product_name, "Apples")
        self.assertEqual(movement.variant_label, "Loose apples")
        self.assertEqual(StockMovement.objects.filter(variant_key=variant_key).count(), 2)

    def test_database_guards_history_and_balance_bounds(self):
        movement = self.move(StockMovement.Kind.OPENING, "1.2", "open")
        with self.assertRaises(PermissionDenied):
            movement.delete()
        with self.assertRaises(PermissionDenied):
            StockMovement.objects.filter(pk=movement.pk).update(reason="rewrite")
        statements = [
            ("UPDATE catalog_stockmovement SET reason = 'rewrite' WHERE id = %s", movement.pk),
            ("DELETE FROM catalog_stockmovement WHERE id = %s", movement.pk),
            (
                "UPDATE catalog_productvariant SET inventory_unit = 'each' WHERE id = %s",
                self.variant.pk,
            ),
        ]
        for sql, key in statements:
            with self.subTest(sql=sql), self.assertRaises(IntegrityError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql, [key])
        balances = InventoryBalance.objects.filter(variant=self.variant)
        for values in [{"on_hand": -1}, {"reserved": 2}]:
            with (
                self.subTest(values=values),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                balances.update(**values)
        balances.update(low_stock_threshold=Decimal("0.05"))
        self.assertEqual(balances.get().low_stock_threshold, Decimal("0.05"))
        each = create_product(name="Packaged apples", category=self.product.category, stock=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            InventoryBalance.objects.filter(variant=each.default_variant).update(
                low_stock_threshold=Decimal("0.05")
            )
        self.variant.inventory_unit = ProductVariant.Unit.EACH
        with self.assertRaisesMessage(ValidationError, "unit cannot change"):
            self.variant.save()


class StockConcurrencyTests(TransactionTestCase):
    def test_competing_deductions_cannot_both_spend_the_last_unit(self):
        variant = Product.objects.create(
            name="Box", category=Category.objects.create(name="Packaged")
        ).default_variant
        record_stock_movement(
            variant, kind=StockMovement.Kind.OPENING, amount=1, operation_key="open", reason="New"
        )
        barrier = Barrier(2, timeout=5)

        def deduct(key):
            try:
                barrier.wait()
                record_stock_movement(
                    variant,
                    kind=StockMovement.Kind.ORDER,
                    amount=-1,
                    operation_key=key,
                    reason="Order",
                )
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(deduct, ["first-order", "second-order"]))
        self.assertEqual(sorted(outcomes), [False, True])
        self.assertEqual(InventoryBalance.objects.get(variant=variant).available, Decimal("0"))
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.ORDER).count(), 1)
