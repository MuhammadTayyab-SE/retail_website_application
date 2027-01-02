from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerProfile
from catalog.models import ProductVariant
from checkout.models import CartTransfer, CustomerCart
from checkout.services import place_order, policy_totals, priced_items, quote_snapshot
from tests.test_checkout import details, fixture


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class OwnedCartTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("shopper", email="shopper@example.test")
        self.profile = CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )
        self.client.force_login(user)
        self.product, self.policy = fixture(stock=8)
        self.variant = self.product.default_variant
        self.line_id = f"live-{self.product.pk}:{self.variant.pk}"
        self.cart_url = reverse("customer:cart")

    def post_cart(self, data, client=None):
        return (client or self.client).post(
            self.cart_url, data, content_type="application/json", secure=True
        )

    def make_order(self, quantity=1):
        items = [{"id": self.line_id, "quantity": quantity}]
        lines = priced_items(items)
        quote = quote_snapshot(lines, policy_totals(lines, self.policy, "Lahore"))
        return place_order(items, details(), self.profile.user, uuid4(), quote)

    def test_cart_is_private_persistent_and_protected_by_expected_version(self):
        items = [{"id": self.line_id, "quantity": 2}]
        reply = self.post_cart({"version": 0, "items": items}).json()
        self.assertEqual(reply["items"][0][1]["quantity"], 2)
        self.assertEqual(reply["items"][0][1]["salePrice"], 7500)
        same_user = Client()
        same_user.force_login(self.profile.user)
        self.assertEqual(same_user.get(self.cart_url, secure=True).json(), reply)
        stale = self.post_cart({"version": 0, "items": []}, same_user)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["items"], reply["items"])
        self.assertEqual(Client().get(self.cart_url, secure=True).status_code, 302)
        other = get_user_model().objects.create_user("other", email="other@example.test")
        CustomerProfile.objects.create(
            user=other, email=other.email, email_verified_at=timezone.now()
        )
        other_client = Client()
        other_client.force_login(other)
        self.assertEqual(other_client.get(self.cart_url, secure=True).json()["items"], [])

    def test_guest_cart_transfer_adds_valid_quantities_once_and_reports_invalid_input(self):
        self.post_cart({"version": 0, "items": [{"id": self.line_id, "quantity": "2"}]})
        transfer = {
            "transfer": str(uuid4()),
            "items": [
                {"id": self.line_id, "quantity": "3"},
                {"id": "deal-87654", "quantity": 1},
                {"id": self.line_id, "quantity": "9"},
            ],
        }
        first = self.post_cart(transfer).json()
        self.assertEqual(first["items"][0][1]["quantity"], 5)
        self.assertEqual(len(first["issues"]), 2)
        self.assertEqual(self.post_cart(transfer).json()["items"], first["items"])
        self.assertEqual(CartTransfer.objects.count(), 1)

    def test_buy_again_uses_live_prices_and_skips_removed_original_sku(self):
        order = self.make_order()
        item = order.items.get()
        ProductVariant.objects.filter(pk=self.variant.pk).update(sale_price="65.00")
        url = reverse("customer:buy-item-again", args=[order.public_id, item.pk])
        self.assertEqual(self.client.post(url, secure=True).status_code, 302)
        saved = self.client.get(self.cart_url, secure=True).json()["items"]
        self.assertEqual(saved[0][1]["salePrice"], 6500)
        item.refresh_from_db()
        self.assertEqual(str(item.unit_price), "75.00")
        order_again = reverse("customer:buy-again", args=[order.public_id])
        order.items.filter(pk=item.pk).update(variant=None)
        redirect_response = self.client.post(order_again, secure=True)
        response = self.client.get(redirect_response["Location"], secure=True)
        self.assertContains(response, "original option is unavailable")
        self.assertEqual(CustomerCart.objects.get().items[0]["quantity"], "1")

    def buy_again(self, order):
        url = reverse("customer:buy-again", args=[order.public_id])
        redirect_response = self.client.post(url, secure=True)
        location = redirect_response["Location"]
        return location, self.client.get(location, secure=True)

    def test_buy_again_opens_checkout_without_a_notice_when_nothing_changed(self):
        location, response = self.buy_again(self.make_order(quantity=2))
        self.assertEqual(location, reverse("checkout"))
        self.assertNotContains(response, "checkout-messages")
        self.assertEqual(CustomerCart.objects.get().items, [{"id": self.line_id, "quantity": "2"}])

    def test_buy_again_reports_changed_price_and_existing_cart_items_at_checkout(self):
        order = self.make_order()
        self.post_cart({"version": 0, "items": [{"id": self.line_id, "quantity": "2"}]})
        ProductVariant.objects.filter(pk=self.variant.pk).update(sale_price="65.00")
        location, response = self.buy_again(order)
        self.assertEqual(location, reverse("checkout"))
        self.assertContains(response, "has changed from PKR 75.00 to PKR 65.00.")
        self.assertContains(response, "Your cart already had items in it.")
        self.assertEqual(CustomerCart.objects.get().items, [{"id": self.line_id, "quantity": "3"}])

    def test_buy_again_reports_skipped_items_at_checkout(self):
        order = self.make_order()
        item = order.items.get()
        item.pk, item.variant, item.name, item.sku = None, None, "Retired milk", "RETIRED"
        item.save()
        location, response = self.buy_again(order)
        self.assertEqual(location, reverse("checkout"))
        self.assertContains(response, "Retired milk could not be added.")
        self.assertNotContains(response, "Your cart already had items in it.")

    def test_buy_again_stays_on_the_order_when_nothing_can_be_added(self):
        order = self.make_order(quantity=8)
        location, response = self.buy_again(order)
        self.assertEqual(location, reverse("customer:order-detail", args=[order.public_id]))
        self.assertContains(response, "Checkout milk could not be added.")
        self.assertEqual(CustomerCart.objects.get().items, [])

    def test_checkout_removes_only_purchased_quantity_from_owned_cart(self):
        self.post_cart({"version": 0, "items": [{"id": self.line_id, "quantity": "3"}]})
        self.make_order(quantity=2)
        self.assertEqual(CustomerCart.objects.get().items, [{"id": self.line_id, "quantity": "1"}])
