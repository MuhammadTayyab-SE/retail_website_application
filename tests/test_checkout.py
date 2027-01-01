import hashlib
import json
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from access.models import CustomerProfile
from catalog.inventory import record_stock_movement
from catalog.models import Category, Product, ProductVariant, StockMovement
from checkout.labels import LabelForm, label_pdf
from checkout.models import DeliveryPolicy, Order, OrderItem
from checkout.services import (
    CheckoutError,
    place_order,
    policy_totals,
    priced_items,
    quote_snapshot,
)
from tests.catalog_fixtures import create_product, set_variant_stock


def fixture(*, stock=5):
    category = Category.objects.create(name="Checkout dairy")
    product = create_product(
        name="Checkout milk",
        category=category,
        sku="CHECKOUT-MILK",
        unit="each",
        regular_price=Decimal("100.00"),
        stock=stock,
        is_on_sale=True,
        sale_price="75.00",
    )
    policy = DeliveryPolicy.objects.create(
        enabled=True,
        delivery_fee=Decimal("150.00"),
        free_delivery_threshold=Decimal("1000"),
        minimum_order=0,
        tax_rate=Decimal("5"),
        allowed_cities=["Lahore"],
    )
    return product, policy


def details(key=None):
    return {
        "email": "checkout@example.test",
        "phone": "+923001234567",
        "first_name": "Test",
        "last_name": "Customer",
        "address": "42 Test Street",
        "landmark": "",
        "city": "Lahore",
        "postal_code": "",
        "notes": "",
        "payment_method": "cod",
        "delivery_method": "delivery",
        "idempotency_key": str(key or uuid.uuid4()),
    }


@override_settings(ALLOWED_HOSTS=["testserver"])
class CheckoutTests(TestCase):
    def setUp(self):
        self.product, self.policy = fixture()
        self.items = [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 2}
        ]

    def quote(self, items=None, client=None, method="delivery"):
        return (client or self.client).post(
            reverse("checkout-quote"),
            data=json.dumps(
                {
                    "items": self.items if items is None else items,
                    "city": "Lahore",
                    "delivery_method": method,
                }
            ),
            content_type="application/json",
        )

    def payload(self, client=None):
        client = client or self.client
        response = client.get(reverse("checkout"))
        quote = self.quote(client=client).json()
        return {
            "items": self.items,
            "details": details(response.context["form"]["idempotency_key"].value()),
            "quote_token": quote["quote_token"],
        }

    def prepare(self, payload, client=None):
        return (client or self.client).post(
            reverse("checkout-review"), data=json.dumps(payload), content_type="application/json"
        )

    def place(self, payload, client=None, agreements=None):
        client = client or self.client
        prepared = self.prepare(payload, client=client)
        if prepared.status_code != 200:
            return prepared
        body = {}
        if agreements is None:
            body = {"accept_terms": True, "accept_returns": True}
        else:
            body = agreements
        return client.post(
            reverse("checkout-place"), data=json.dumps(body), content_type="application/json"
        )

    def test_save_checkout_address_is_opt_in_and_idempotent(self):
        user = get_user_model().objects.create_user(
            "save-address", email="saved@example.test", first_name="Profile name"
        )
        profile = CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )
        self.client.force_login(user)
        payload = self.payload()
        self.client.post(
            reverse("checkout-draft"),
            {"first_name": "Edited name"},
            content_type="application/json",
        )
        payload["details"].update(save_address=True, address_label="Home")
        self.assertEqual(self.place(payload).status_code, 200)
        self.assertEqual(self.place(payload).status_code, 200)
        saved = profile.addresses.get()
        self.assertTrue(saved.is_default)
        self.assertEqual(saved.address, payload["details"]["address"])
        self.assertNotIn("checkout_draft", self.client.session)
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Profile name")
        saved.address = "New address"
        saved.save(update_fields=["address"])
        self.assertEqual(Order.objects.get().address["address"], payload["details"]["address"])

    def test_quote_reprices_cart_and_applies_current_rules(self):
        self.items[0].update(price="0.01", discount_percentage=100)
        response = self.quote()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["subtotal"], "150.00")
        self.assertEqual(data["delivery_fee"], "150.00")
        self.assertEqual(data["tax"], "7.50")
        self.assertEqual(data["total"], "307.50")
        self.assertEqual(data["free_delivery_remaining"], "850.00")
        self.assertEqual(data["items"][0]["regular_price"], "100.00")

    def test_weight_quote_placement_and_receipt_preserve_exact_quantities(self):
        loose = create_product(
            name="Loose apples",
            category=self.product.category,
            unit="kg",
            regular_price="10.05",
            stock="2.1",
        )
        variant = loose.default_variant
        line_id = f"live-{loose.pk}:{variant.pk}"
        for quantity, normalized, line_total in [
            ("0.01", "0.01", "0.10"),
            ("0.3", "0.3", "3.02"),
            ("1.20", "1.2", "12.06"),
            ("1.23", "1.23", "12.36"),
        ]:
            with self.subTest(quantity=quantity):
                response = self.quote([{"id": line_id, "quantity": quantity}])
                self.assertEqual(response.status_code, 200)
                quoted = response.json()["items"][0]
                self.assertEqual(quoted["quantity"], normalized)
                self.assertEqual(quoted["stock"], "2.1")
                self.assertEqual(quoted["line_total"], line_total)
                self.assertEqual(quoted["unit"], "kg")

        self.items = [{"id": line_id, "quantity": "1.23"}]
        payload = self.payload()
        first = self.place(payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.place(payload).json(), first.json())
        order = Order.objects.get()
        line = order.items.get()
        self.assertEqual(line.quantity, Decimal("1.23"))
        self.assertEqual(line.inventory_unit, "kg")
        self.assertEqual(line.line_total, Decimal("12.36"))
        variant.refresh_from_db()
        self.assertEqual(variant.available_stock, Decimal("0.87"))
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.ORDER).count(), 1)
        self.assertContains(self.client.get(first.json()["confirmation_url"]), "1.23 kg")
        receipt = self.client.get(reverse("checkout-receipt", args=[order.public_id]))
        reader = PdfReader(BytesIO(b"".join(receipt.streaming_content)))
        self.assertIn("1.23 kg", "".join(page.extract_text() for page in reader.pages))
        options = {**LabelForm(order=order).initial, "format": "a4", "contents": "full"}
        label = label_pdf(order, options)
        self.assertIn("1.23 kg", "".join(page.extract_text() for page in PdfReader(label).pages))

    def test_rejects_fractional_pieces_after_duplicate_line_aggregation(self):
        line_id = self.items[0]["id"]
        response = self.quote(
            [
                {"id": line_id, "quantity": "0.2"},
                {"id": line_id, "quantity": "0.8"},
            ]
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("whole number", response.json()["error"])
        stale = self.quote([{"id": f"live-{self.product.pk}", "quantity": "1"}])
        self.assertEqual(stale.status_code, 400)
        self.assertIn("outdated", stale.json()["error"])

    def test_checkout_rejects_amounts_beyond_saved_line_and_order_capacity(self):
        expensive = create_product(
            name="High-value item",
            category=self.product.category,
            regular_price="9000000000",
            stock=20000,
        )
        line_id = f"live-{expensive.pk}:{expensive.default_variant.pk}"
        response = self.quote([{"id": line_id, "quantity": "20000"}])
        self.assertEqual(response.status_code, 400)
        self.assertIn("item total is too large", response.json()["error"])

        other = create_product(
            name="Second high-value item",
            category=self.product.category,
            regular_price="8000000000",
            stock=10000,
        )
        response = self.quote(
            [
                {"id": line_id, "quantity": "10000"},
                {"id": f"live-{other.pk}:{other.default_variant.pk}", "quantity": "10000"},
            ]
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("order total is too large", response.json()["error"])
        self.assertFalse(Order.objects.exists())

    def test_delivery_threshold_is_inclusive_and_dynamic(self):
        self.policy.free_delivery_threshold = Decimal("150.00")
        self.policy.save()
        self.assertEqual(self.quote().json()["delivery_fee"], "0.00")
        self.policy.free_delivery_threshold = Decimal("150.01")
        self.policy.save()
        self.assertEqual(self.quote().json()["delivery_fee"], "150.00")

    def test_minimum_city_and_disabled_policy_are_enforced(self):
        payload = self.payload()
        self.policy.minimum_order = 200
        self.policy.save()
        self.assertEqual(self.place(payload).status_code, 409)
        self.assertFalse(Order.objects.exists())
        self.policy.minimum_order = 0
        self.policy.allowed_cities = ["Karachi"]
        self.policy.save()
        self.assertEqual(self.place(payload).status_code, 409)
        self.policy.enabled = False
        self.policy.save()
        self.assertEqual(self.quote().status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_missing_policy_disables_checkout_without_seeding_defaults(self):
        DeliveryPolicy.objects.all().delete()
        response = self.client.get(reverse("checkout"))
        self.assertContains(response, "Checkout is not available right now")
        self.assertContains(response, "checkout/checkout.css")
        self.assertEqual(self.quote().status_code, 400)
        self.assertFalse(DeliveryPolicy.objects.exists())

    def test_guest_order_snapshots_prices_and_decrements_stock_once(self):
        payload = self.payload()
        first = self.place(payload)
        second = self.place(payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(Order.objects.count(), 1)
        order = Order.objects.get()
        self.assertEqual(order.total, Decimal("307.50"))
        self.assertEqual(order.payment_status, "unpaid")
        self.assertIsNone(order.user_id)
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.available_stock, 3)
        Product.objects.filter(pk=self.product.pk).update(name="Changed name")
        ProductVariant.objects.filter(pk=self.product.default_variant.pk).update(regular_price=500)
        line = order.items.get()
        self.assertEqual(line.name, "Checkout milk")
        self.assertEqual(line.unit_price, Decimal("75.00"))

    def test_opening_another_checkout_tab_keeps_the_first_checkout_valid(self):
        first = self.payload()
        second = self.payload()
        self.assertNotEqual(
            first["details"]["idempotency_key"], second["details"]["idempotency_key"]
        )
        self.assertEqual(self.place(first).status_code, 200)
        self.assertEqual(self.place(first).status_code, 200)
        self.assertEqual(Order.objects.count(), 1)

    def test_guest_confirmation_is_private_and_idempotency_owner_is_checked(self):
        payload = self.payload()
        response = self.place(payload)
        url = response.json()["confirmation_url"]
        self.assertEqual(self.client.get(url).status_code, 200)
        other = Client()
        self.assertEqual(other.get(url).status_code, 404)
        other.get(reverse("checkout"))
        self.assertEqual(self.place(payload, client=other).status_code, 409)
        self.assertEqual(Order.objects.count(), 1)

    def test_account_order_is_hidden_from_other_accounts_even_in_same_browser(self):
        user = get_user_model().objects.create_user(
            username="checkout-owner", password="Test-only-password1"
        )
        other = get_user_model().objects.create_user(
            username="checkout-other", password="Test-only-password2"
        )
        self.client.force_login(user)
        response = self.place(self.payload())
        order = Order.objects.get()
        self.assertEqual(order.user_id, user.pk)
        self.client.force_login(other)
        self.assertEqual(self.client.get(response.json()["confirmation_url"]).status_code, 404)

    def test_invalid_cart_quantities_hidden_products_and_tampered_quotes_fail(self):
        for quantity in (0, -1, True, 1.5, "2.1", "NaN", "Infinity", "1e2", "0.05", 2147483648):
            with self.subTest(quantity=quantity):
                self.assertEqual(
                    self.quote(
                        [
                            {
                                "id": f"live-{self.product.pk}:{self.product.default_variant.pk}",
                                "quantity": quantity,
                            }
                        ]
                    ).status_code,
                    400,
                )
        self.assertEqual(self.quote([]).status_code, 400)
        self.assertEqual(self.quote([{"id": "not-a-product", "quantity": 1}]).status_code, 400)
        payload = self.payload()
        payload["quote_token"] = "tampered"
        self.assertEqual(self.place(payload).status_code, 409)
        self.product.is_active = False
        self.product.save()
        self.assertEqual(self.quote().status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_stock_or_price_changes_reject_order_and_roll_back(self):
        payload = self.payload()
        set_variant_stock(self.product.default_variant, 1)
        self.assertEqual(self.place(payload).status_code, 409)
        self.assertFalse(Order.objects.exists())
        set_variant_stock(self.product.default_variant, 5)
        ProductVariant.objects.filter(pk=self.product.default_variant.pk).update(
            regular_price=200, sale_price=150
        )
        self.assertEqual(self.place(payload).status_code, 409)
        self.assertFalse(Order.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.available_stock, 5)

    def test_reused_key_with_changed_details_is_not_a_second_order(self):
        payload = self.payload()
        self.assertEqual(self.place(payload).status_code, 200)
        payload["details"]["address"] = "A different address"
        self.assertEqual(self.place(payload).status_code, 409)
        self.assertEqual(Order.objects.count(), 1)

    def test_variant_prices_and_independent_variant_stock(self):
        variant = ProductVariant.objects.create(
            product=self.product,
            sku="CHECKOUT-LARGE",
            regular_price=Decimal("120"),
            sale_price=Decimal("90"),
            is_on_sale=True,
        )
        set_variant_stock(variant, 2)
        items = [{"id": f"live-{self.product.pk}:{variant.pk}", "quantity": 2}]
        quote = self.quote(items).json()
        self.assertEqual(quote["subtotal"], "180.00")
        self.assertEqual(quote["items"][0]["regular_price"], "120.00")
        combined = items + [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}
        ]
        stock = self.quote(combined).json()["items"]
        self.assertEqual([item["stock"] for item in stock], ["2", "5"])
        default_id = f"live-{self.product.pk}:{self.product.default_variant.pk}"
        items.append({"id": default_id, "quantity": 5})
        self.assertEqual(self.quote(items).status_code, 200)
        items[-1]["quantity"] = 6
        self.assertEqual(self.quote(items).status_code, 400)

    def test_replays_order_with_legacy_variant_fingerprint(self):
        customer = AnonymousUser()
        owner = uuid.uuid4()
        submitted = details()
        lines = priced_items(self.items)
        accepted = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        order = place_order(self.items, submitted, customer, owner, accepted)
        legacy_payload = {
            "items": [
                [
                    self.product.pk,
                    self.product.default_variant.pk,
                    str(self.items[0]["quantity"]),
                    False,
                ]
            ],
            "details": {key: value for key, value in submitted.items() if key != "idempotency_key"},
        }
        order.request_fingerprint = hashlib.sha256(
            json.dumps(legacy_payload, sort_keys=True).encode()
        ).hexdigest()
        order.save(update_fields=["request_fingerprint"])

        replay = place_order(self.items, submitted, customer, owner, accepted)
        self.assertEqual(replay.pk, order.pk)
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.ORDER).count(), 1)

    def test_variant_lines_deduct_once_per_variant_and_bulk_insert_order_lines(self):
        variant = ProductVariant.objects.create(
            product=self.product,
            sku="CHECKOUT-LARGE",
            regular_price=Decimal("120"),
            sale_price=Decimal("90"),
            is_on_sale=True,
        )
        set_variant_stock(variant, 4)
        items = self.items + [{"id": f"live-{self.product.pk}:{variant.pk}", "quantity": 1}]
        lines = priced_items(items)
        accepted = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        with CaptureQueriesContext(connection) as queries:
            order = place_order(items, details(), AnonymousUser(), uuid.uuid4(), accepted)
        stock_updates = [
            q for q in queries if q["sql"].startswith('UPDATE "catalog_inventorybalance"')
        ]
        line_inserts = [
            q for q in queries if q["sql"].startswith('INSERT INTO "checkout_orderitem"')
        ]
        self.assertEqual(len(stock_updates), 2)
        self.assertEqual(len(line_inserts), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.available_stock, 3)
        variant.refresh_from_db()
        self.assertEqual(variant.available_stock, 3)
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.ORDER).count(), 2)
        self.assertEqual(order.items.count(), 2)
        self.assertEqual(order.subtotal, Decimal("240.00"))

    def test_csrf_and_contact_validation(self):
        strict = Client(enforce_csrf_checks=True)
        strict.get(reverse("checkout"))
        self.assertEqual(
            strict.post(
                reverse("checkout-quote"), data="{}", content_type="application/json"
            ).status_code,
            403,
        )
        payload = self.payload()
        payload["details"]["phone"] = "abc"
        response = self.place(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("phone", response.json()["fields"])
        self.assertFalse(Order.objects.exists())

    def test_approved_lahore_rules_and_manual_driving_distance_review(self):
        DeliveryPolicy.objects.filter(pk=1).update(
            delivery_fee=200,
            free_delivery_threshold=5000,
            minimum_order=1500,
            tax_rate=0,
            origin_latitude=Decimal("31.51803832601811"),
            origin_longitude=Decimal("74.3561177711566"),
            delivery_radius_km=10,
            distance_verification="manual",
        )
        set_variant_stock(self.product.default_variant, 10)
        ProductVariant.objects.filter(pk=self.product.default_variant.pk).update(
            regular_price=1000, is_on_sale=False
        )
        below = self.quote(
            [{"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}]
        )
        self.assertEqual(below.status_code, 200)
        self.assertFalse(below.json()["can_place_order"])
        self.assertEqual(len(below.json()["items"]), 1)
        self.assertEqual(self.quote().json()["total"], "2200.00")
        free = self.quote(
            [{"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 5}]
        ).json()
        self.assertEqual(free["delivery_fee"], "0.00")
        self.assertEqual(free["total"], "5000.00")
        response = self.place(self.payload())
        order = Order.objects.get()
        self.assertEqual(order.status, "placed")
        self.assertTrue(order.needs_distance_review)
        self.assertEqual(order.policy_snapshot["delivery_radius_km"], "10.00")
        self.assertContains(
            self.client.get(response.json()["confirmation_url"]), "pending delivery-distance review"
        )

    def test_order_failure_rolls_back_lines_and_stock(self):
        second = create_product(
            name="Second milk",
            category=self.product.category,
            unit="each",
            regular_price=10,
            stock=5,
        )
        items = self.items + [
            {"id": f"live-{second.pk}:{second.default_variant.pk}", "quantity": 1}
        ]
        lines = priced_items(items)
        accepted = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))

        def fail_insert(*args, **kwargs):
            self.product.refresh_from_db()
            second.refresh_from_db()
            self.assertEqual(
                (
                    self.product.default_variant.available_stock,
                    second.default_variant.available_stock,
                ),
                (3, 4),
            )
            raise RuntimeError("Synthetic line-insert failure")

        with patch("checkout.services.OrderItem.objects.bulk_create", side_effect=fail_insert):
            with self.assertRaises(RuntimeError):
                place_order(items, details(), AnonymousUser(), uuid.uuid4(), accepted)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(OrderItem.objects.exists())
        self.product.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(
            (self.product.default_variant.available_stock, second.default_variant.available_stock),
            (5, 5),
        )

    def test_configuration_command_validates_rules_without_partial_updates(self):
        rules = {
            "pickup_enabled": True,
            "pickup_fee": "0.00",
            "pickup_minimum_order": "0.00",
            "enabled": True,
            "cash_on_delivery": True,
            "delivery_fee": "200.00",
            "free_delivery_threshold": "5000.00",
            "minimum_order": "1500.00",
            "tax_rate": "0.00",
            "allowed_cities": ["Lahore"],
            "delivery_radius_km": "10.00",
            "origin_latitude": "31.51803832601811",
            "origin_longitude": "74.3561177711566",
            "distance_verification": "manual",
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            path.write_text(json.dumps(rules))
            call_command("configure_checkout", str(path), verbosity=0)
            self.policy.refresh_from_db()
            self.assertEqual(self.policy.delivery_fee, Decimal("200.00"))
            rules["delivery_fee"] = "-1.00"
            path.write_text(json.dumps(rules))
            with self.assertRaises(CommandError):
                call_command("configure_checkout", str(path))
            self.policy.refresh_from_db()
            self.assertEqual(self.policy.delivery_fee, Decimal("200.00"))

    def test_below_minimum_still_returns_summary_and_blocks_order(self):
        self.policy.minimum_order = 1500
        self.policy.save()
        quote = self.quote()
        self.assertEqual(quote.status_code, 200)
        data = quote.json()
        self.assertEqual(data["items"][0]["name"], self.product.name)
        self.assertEqual(data["subtotal"], "150.00")
        self.assertFalse(data["can_place_order"])
        self.assertIn("minimum order", data["error"])
        self.assertEqual(self.place(self.payload()).status_code, 409)

    def test_out_of_area_quote_keeps_totals_and_blocks_order(self):
        self.policy.allowed_cities = ["Karachi"]
        self.policy.save()
        data = self.quote().json()
        self.assertEqual(data["total"], "307.50")
        self.assertEqual(len(data["items"]), 1)
        self.assertFalse(data["can_place_order"])
        self.assertEqual(data["error"], "Delivery is not available in this city.")

    def test_pickup_only_store_disallows_delivery(self):
        self.policy.delivery_enabled = False
        self.policy.pickup_enabled = True
        self.policy.save()
        form = self.client.get(reverse("checkout")).context["form"]
        self.assertEqual(list(form.fields["delivery_method"].choices), [("pickup", "Store Pickup")])
        self.assertEqual(form["delivery_method"].value(), "pickup")
        self.assertFalse(self.quote(method="delivery").json().get("can_place_order", False))
        self.assertTrue(self.quote(method="pickup").json()["can_place_order"])

    def test_pickup_is_free_without_minimum_or_delivery_address(self):
        self.policy.pickup_enabled = True
        self.policy.minimum_order = 1500
        self.policy.save()
        response = self.client.get(reverse("checkout"))
        quote = self.quote(method="pickup").json()
        self.assertTrue(quote["can_place_order"])
        self.assertEqual(quote["delivery_fee"], "0.00")
        self.assertIsNone(quote["free_delivery_remaining"])
        values = details(response.context["form"]["idempotency_key"].value())
        values.update(delivery_method="pickup")
        values.pop("address")
        values.pop("city")
        response = self.place(
            {"items": self.items, "details": values, "quote_token": quote["quote_token"]}
        )
        self.assertEqual(response.status_code, 200)
        order = Order.objects.get()
        self.assertEqual(order.delivery_method, "pickup")
        self.assertEqual(order.address["address"], "")
        self.assertEqual(order.delivery_fee, Decimal("0.00"))
        self.assertEqual(order.status, "placed")
        self.assertContains(
            self.client.get(response.json()["confirmation_url"]), "Payment is due at pickup"
        )

    def test_online_methods_and_unavailable_instant_cannot_place_order(self):
        payload = self.payload()
        for name in ("card", "wallet", "jazzcash", "easypaisa"):
            payload["details"]["payment_method"] = name
            self.assertEqual(self.place(payload).status_code, 400)
        payload["details"].update(
            payment_method="bank_transfer", payment_transaction_id="TX-DISABLED"
        )
        self.assertEqual(self.place(payload).status_code, 400)
        payload["details"].update(payment_method="cod", delivery_method="instant")
        self.assertEqual(self.place(payload).status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_template_shows_current_checkout_without_footer_instant_or_removed_options(self):
        self.policy.pickup_enabled = True
        self.policy.save()
        response = self.client.get(reverse("checkout"))
        for text in (
            "Cart Item",
            "Standard",
            "Store Pickup",
            "Shipping / Pickup method",
            "Payment method",
            "Cash on Delivery (COD) / Pickup",
            "Review your groceries and delivery details.",
        ):
            self.assertContains(response, text)
        for removed in (
            "Instant",
            "Credit / Debit Card",
            "JazzCash / Easypaisa / Raast",
            "Card number",
            "Expiry date",
            "CVV / CVC",
            "Mobile wallet account number",
            "Bank Transfer",
        ):
            self.assertNotContains(response, removed)
        self.assertContains(response, 'id="masthead"')
        self.assertContains(response, 'class="checkout-progress"')
        self.assertNotContains(response, "checkout-breadcrumb")
        self.assertNotContains(response, 'id="footer-3"')
        self.assertNotContains(response, "storefront-footer-green")
        self.assertNotContains(response, "card_number")
        self.assertNotContains(response, "jazzcash")

    def enable_bank_transfer(self):
        self.policy.bank_transfer_enabled = True
        self.policy.bank_name = "Shera Test Bank"
        self.policy.bank_account_title = "Shera Store (Pvt) Ltd"
        self.policy.bank_account_number = "PK00TEST1234567890"
        self.policy.bank_iban = "PK00TEST0000000000000000"
        self.policy.bank_instructions = "Share the transfer receipt with customer support."
        self.policy.save()

    def test_template_shows_admin_bank_details_and_transaction_dialog(self):
        self.enable_bank_transfer()
        response = self.client.get(reverse("checkout"))
        for text in (
            "Bank Transfer",
            "Shera Test Bank",
            "Shera Store (Pvt) Ltd",
            "PK00TEST1234567890",
            "PK00TEST0000000000000000",
            "Share the transfer receipt with customer support.",
            "Enter transaction ID",
            "Transaction ID required before placing your order.",
            "Enter your transaction ID",
            "Save transaction ID",
            "Transaction ID",
        ):
            self.assertContains(response, text)
        self.assertContains(response, 'value="bank_transfer"')
        self.assertContains(response, 'id="checkout-transaction-dialog"')
        self.assertContains(response, 'name="payment_transaction_id"')
        self.assertContains(response, 'form="checkout-form"')
        self.assertContains(response, 'id="masthead"')
        self.assertNotContains(response, 'id="footer-3"')
        form = response.context["form"]
        self.assertEqual(
            list(form.fields["payment_method"].choices),
            [("cod", "Cash on delivery / pickup"), ("bank_transfer", "Bank Transfer")],
        )

    def test_bank_transfer_requires_transaction_id_and_persists_receipt_details(self):
        self.enable_bank_transfer()
        payload = self.payload()
        payload["details"].update(payment_method="bank_transfer", payment_transaction_id="   ")
        response = self.place(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("payment_transaction_id", response.json()["fields"])
        self.assertFalse(Order.objects.exists())
        payload["details"].pop("payment_transaction_id")
        self.assertEqual(self.place(payload).status_code, 400)
        self.assertFalse(Order.objects.exists())
        payload["details"]["payment_transaction_id"] = "  TXN-9001  "
        response = self.place(payload)
        self.assertEqual(response.status_code, 200)
        order = Order.objects.get()
        self.assertEqual(order.payment_method, "bank_transfer")
        self.assertEqual(order.payment_transaction_id, "TXN-9001")
        self.assertEqual(order.payment_status, "unpaid")
        self.assertEqual(order.total, Decimal("307.50"))
        confirmation = self.client.get(response.json()["confirmation_url"])
        self.assertContains(confirmation, "Bank transfer")
        self.assertContains(confirmation, "Transaction ID: TXN-9001")
        self.assertContains(
            confirmation,
            "We will verify your bank transfer using the transaction ID you provided.",
        )
        self.assertNotContains(confirmation, "Payment is due on delivery")
        pdf = self.client.get(reverse("checkout-receipt", args=[order.public_id]))
        reader = PdfReader(BytesIO(b"".join(pdf.streaming_content)))
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Bank transfer", text)
        self.assertIn("Transaction ID: TXN-9001", text)
        self.assertIn("We will verify your bank transfer", text)
        self.assertNotIn("Cash on delivery", text)
        self.assertEqual(self.place(payload).status_code, 200)
        self.assertEqual(Order.objects.count(), 1)
        changed = json.loads(json.dumps(payload))
        changed["details"]["payment_transaction_id"] = "TXN-OTHER"
        self.assertEqual(self.place(changed).status_code, 409)
        self.assertEqual(Order.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.available_stock, 3)

    def test_bank_transfer_works_without_cod_and_requires_bank_details(self):
        self.policy.cash_on_delivery = False
        self.enable_bank_transfer()
        page = self.client.get(reverse("checkout"))
        self.assertTrue(page.context["checkout_enabled"])
        self.assertEqual(page.context["form"]["payment_method"].value(), "bank_transfer")
        self.assertContains(page, "Bank Transfer")
        payload = self.payload()
        payload["details"].update(payment_method="cod")
        self.assertEqual(self.place(payload).status_code, 400)
        payload["details"].update(
            payment_method="bank_transfer", payment_transaction_id="TXN-COD-OFF"
        )
        self.assertEqual(self.place(payload).status_code, 200)
        self.assertEqual(Order.objects.count(), 1)
        DeliveryPolicy.objects.filter(pk=1).update(
            bank_transfer_enabled=True, bank_name="", bank_account_title="", bank_account_number=""
        )
        page = self.client.get(reverse("checkout"))
        self.assertFalse(page.context["checkout_enabled"])
        self.assertIsNone(page.context["bank_details"])
        self.assertNotContains(page, "Bank Transfer")
        payload = self.payload()
        payload["details"].update(
            payment_method="bank_transfer", payment_transaction_id="TXN-NO-BANK"
        )
        self.assertEqual(self.place(payload).status_code, 400)
        self.assertEqual(Order.objects.count(), 1)

    def test_place_order_service_rejects_unavailable_or_unidentified_bank_transfer(self):
        items = self.items
        lines = priced_items(items)
        accepted = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        submitted = details()
        submitted.update(payment_method="bank_transfer", payment_transaction_id="TXN-1")
        with self.assertRaisesRegex(CheckoutError, "not available"):
            place_order(items, submitted, AnonymousUser(), uuid.uuid4(), accepted)
        self.assertFalse(Order.objects.exists())
        self.enable_bank_transfer()
        accepted_bank = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        submitted["payment_transaction_id"] = "  "
        with self.assertRaisesRegex(CheckoutError, "transaction ID"):
            place_order(items, submitted, AnonymousUser(), uuid.uuid4(), accepted_bank)
        self.assertFalse(Order.objects.exists())
        submitted["payment_transaction_id"] = "TXN-2"
        order = place_order(items, submitted, AnonymousUser(), uuid.uuid4(), accepted_bank)
        self.assertEqual(order.payment_method, "bank_transfer")
        self.assertEqual(order.payment_transaction_id, "TXN-2")

    def test_checkout_progress_and_review_flow(self):
        self.enable_bank_transfer()
        page = self.client.get(reverse("checkout"))
        self.assertContains(page, 'class="checkout-progress"', count=1)
        self.assertContains(page, "Cart")
        self.assertContains(page, "Checkout")
        self.assertContains(page, "Review")
        self.assertContains(page, "Complete")
        self.assertContains(page, "Continue to review")
        self.assertNotContains(page, ">Place order<")

        payload = self.payload()
        payload["details"].update(
            payment_method="bank_transfer",
            payment_transaction_id="TXN-REVIEW-1",
        )
        prepared = self.prepare(payload)
        self.assertEqual(prepared.status_code, 200)
        self.assertEqual(prepared.json()["review_url"], reverse("checkout-review"))

        review = self.client.get(reverse("checkout-review"))
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, 'id="masthead"')
        self.assertNotContains(review, 'id="footer-3"')
        self.assertContains(review, "Review your order")
        self.assertContains(review, "Contact information")
        self.assertContains(review, "Delivery address")
        self.assertContains(review, "Bank Transfer")
        self.assertContains(review, "TXN-REVIEW-1")
        self.assertContains(review, "Checkout milk")
        self.assertContains(review, "Terms &amp; Conditions")
        self.assertContains(review, "Return Policy")
        self.assertContains(review, reverse("legal-page", args=["terms-of-use"]))
        self.assertContains(review, reverse("legal-page", args=["returns-and-exchanges"]))
        self.assertContains(review, "Secure checkout")
        self.assertContains(review, "Place order")
        self.assertContains(review, "is-complete")
        self.assertContains(review, 'aria-current="step"')

        blocked = self.client.post(
            reverse("checkout-place"),
            data=json.dumps({"accept_terms": True, "accept_returns": False}),
            content_type="application/json",
        )
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("accept_returns", blocked.json()["fields"])
        self.assertFalse(Order.objects.filter(payment_transaction_id="TXN-REVIEW-1").exists())

        placed = self.client.post(
            reverse("checkout-place"),
            data=json.dumps({"accept_terms": True, "accept_returns": True}),
            content_type="application/json",
        )
        self.assertEqual(placed.status_code, 200)
        Order.objects.get()
        confirmation = self.client.get(placed.json()["confirmation_url"])
        self.assertContains(confirmation, "Complete")
        self.assertContains(confirmation, "receipt-progress")
        self.assertContains(confirmation, "is-complete")
        self.assertContains(confirmation, 'id="footer-3"')

    def test_price_change_before_placing_reloads_the_review_with_the_new_total(self):
        self.assertEqual(self.prepare(self.payload()).status_code, 200)
        old_total = self.client.get(reverse("checkout-review")).context["totals"]["total"]
        ProductVariant.objects.filter(pk=self.product.default_variant.pk).update(
            regular_price=150, is_on_sale=False
        )

        def place():
            return self.client.post(
                reverse("checkout-place"),
                data=json.dumps({"accept_terms": True, "accept_returns": True}),
                content_type="application/json",
            )

        refused = place()
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["review_url"], reverse("checkout-review"))
        self.assertFalse(Order.objects.exists())
        review = self.client.get(refused.json()["review_url"])
        new_total = review.context["totals"]["total"]
        self.assertGreater(new_total, old_total)
        self.assertContains(review, "Prices or delivery charges were refreshed")
        # Without this mark the storefront script covers the page with a preview pop-up.
        self.assertContains(review, 'class="review-place-form" data-live-form')
        self.assertEqual(place().status_code, 200)
        self.assertEqual(Order.objects.get().total, new_total)

    def test_other_refusals_keep_the_reason_on_the_review_page(self):
        self.assertEqual(self.prepare(self.payload()).status_code, 200)
        set_variant_stock(self.product.default_variant, 0)
        refused = self.client.post(
            reverse("checkout-place"),
            data=json.dumps({"accept_terms": True, "accept_returns": True}),
            content_type="application/json",
        )
        self.assertEqual(refused.status_code, 409)
        self.assertNotIn("review_url", refused.json())
        self.assertIn("available", refused.json()["error"])

    def test_returning_from_review_restores_reviewed_details_and_newer_edits(self):
        self.enable_bank_transfer()
        payload = self.payload()
        payload["details"].update(
            payment_method="bank_transfer",
            payment_transaction_id="TXN-BACK",
            billing_address_section="1",
            billing_first_name="Billing",
            billing_last_name="Person",
            billing_address="9 Billing Road",
            billing_city="Karachi",
        )
        self.assertEqual(self.prepare(payload).status_code, 200)
        self.client.post(
            reverse("checkout-draft"), {"first_name": "Newer"}, content_type="application/json"
        )
        form = self.client.get(reverse("checkout")).context["form"]
        self.assertEqual(form["first_name"].value(), "Newer")
        self.assertEqual(form["address"].value(), payload["details"]["address"])
        self.assertEqual(form["payment_method"].value(), "bank_transfer")
        self.assertEqual(form["payment_transaction_id"].value(), "TXN-BACK")
        self.assertEqual(form["billing_address"].value(), "9 Billing Road")
        self.assertFalse(form["billing_same_as_delivery"].value())

    def test_payment_choice_is_kept_after_a_reload_while_it_is_offered(self):
        self.enable_bank_transfer()
        self.client.post(
            reverse("checkout-draft"),
            {"payment_method": "bank_transfer"},
            content_type="application/json",
        )
        form = self.client.get(reverse("checkout")).context["form"]
        self.assertEqual(form["payment_method"].value(), "bank_transfer")
        DeliveryPolicy.objects.update(bank_transfer_enabled=False)
        form = self.client.get(reverse("checkout")).context["form"]
        self.assertEqual(form["payment_method"].value(), "cod")

    def test_default_pack_size_is_named_on_the_order(self):
        ProductVariant.objects.filter(pk=self.product.default_variant.pk).update(
            package_content="1 L"
        )
        self.assertEqual(self.place(self.payload()).status_code, 200)
        self.assertEqual(OrderItem.objects.get().name, "Checkout milk (1 L)")

    def test_review_requires_draft_and_shows_refreshed_quote_message(self):
        self.assertRedirects(self.client.get(reverse("checkout-review")), reverse("checkout"))
        payload = self.payload()
        prepared = self.prepare(payload)
        self.assertEqual(prepared.status_code, 200)
        ProductVariant.objects.filter(pk=self.product.default_variant.pk).update(
            regular_price=200,
            sale_price=150,
        )
        review = self.client.get(reverse("checkout-review"))
        self.assertEqual(review.status_code, 200)
        self.assertContains(review, "Prices or delivery charges were refreshed")
        self.assertContains(review, "PKR 300.00")


class CheckoutConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.product, self.policy = fixture(stock=1)
        self.items = [
            {"id": f"live-{self.product.pk}:{self.product.default_variant.pk}", "quantity": 1}
        ]
        lines = priced_items(self.items)
        self.accepted = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))

    def run_order(self, key):
        close_old_connections()
        try:
            return place_order(
                self.items, details(key), AnonymousUser(), uuid.UUID(int=1), self.accepted
            ).pk
        except CheckoutError:
            return None
        finally:
            close_old_connections()

    def test_competing_orders_cannot_oversell_last_item(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.run_order, [uuid.uuid4(), uuid.uuid4()]))
        self.assertEqual(sum(value is not None for value in results), 1)
        self.assertEqual(Order.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.available_stock, 0)
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.ORDER).count(), 1)

    def test_checkout_and_adjustment_cannot_both_spend_the_last_item(self):
        actor = get_user_model().objects.create_superuser("stock-adjuster")
        variant = self.product.default_variant

        def adjust():
            close_old_connections()
            try:
                record_stock_movement(
                    variant,
                    kind=StockMovement.Kind.ADJUSTMENT,
                    amount=-1,
                    operation_key="manual-adjustment",
                    reason="Count correction",
                    actor=actor,
                )
                return True
            except ValidationError:
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            order = pool.submit(self.run_order, uuid.uuid4())
            adjusted = pool.submit(adjust)
        self.assertNotEqual(order.result() is not None, adjusted.result())
        variant.refresh_from_db()
        self.assertEqual(variant.available_stock, 0)
        self.assertEqual(StockMovement.objects.exclude(kind=StockMovement.Kind.OPENING).count(), 1)

    def test_concurrent_duplicate_submit_returns_one_order(self):
        key = uuid.uuid4()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.run_order, [key, key]))
        self.assertIsNotNone(results[0])
        self.assertEqual(results[0], results[1])
        self.assertEqual(Order.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.default_variant.available_stock, 0)
        self.assertEqual(StockMovement.objects.filter(kind=StockMovement.Kind.ORDER).count(), 1)
