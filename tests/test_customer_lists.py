from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from access.models import CustomerProfile
from checkout.models import CustomerCart
from tests.catalog_fixtures import create_product, set_variant_stock
from tests.test_checkout import fixture


@override_settings(ALLOWED_HOSTS=["testserver"], CUSTOMER_ACCOUNT_ORIGIN="https://testserver")
class CustomerListTests(TestCase):
    def setUp(self):
        self.profile = self.customer("shopper")
        self.client.force_login(self.profile.user)
        self.product, _ = fixture()
        self.variant = self.product.default_variant

    def customer(self, username):
        user = get_user_model().objects.create_user(username, email=f"{username}@example.test")
        return CustomerProfile.objects.create(
            user=user, email=user.email, email_verified_at=timezone.now()
        )

    def named_list(self, name):
        response = self.client.post(reverse("customer:list-create"), {"name": name}, secure=True)
        self.assertEqual(response.status_code, 302)
        return self.profile.shopping_lists.get(name=name)

    def save(self, shopping_list, product=None, variant=None, quantity=""):
        response = self.client.post(
            reverse("customer:save-product", args=[(product or self.product).pk]),
            {
                "shopping_list": shopping_list.pk,
                "variant": variant.pk if variant else "",
                "quantity": quantity,
            },
            secure=True,
        )
        self.assertEqual(response.status_code, 302)

    def test_wishlist_is_unique_and_duplicate_items_update_instead_of_multiplying(self):
        route = reverse("customer:wishlist")
        self.assertContains(self.client.get(route, secure=True), "My wishlist")
        self.client.post(
            reverse("customer:wishlist-state"), {}, content_type="application/json", secure=True
        )
        wishlist = self.profile.shopping_lists.get(is_wishlist=True)
        self.save(wishlist)
        self.save(wishlist)
        self.save(wishlist, variant=self.variant, quantity="1")
        self.save(wishlist, variant=self.variant, quantity="2")
        self.assertEqual(wishlist.items.count(), 2)
        self.assertEqual(wishlist.items.get(variant=self.variant).quantity, 2)
        self.assertIsNone(wishlist.items.get(variant=None).quantity)
        named = self.named_list("Weekly groceries")
        self.save(named, variant=self.variant, quantity="2")
        self.assertEqual(named.items.count(), 1)
        duplicate = self.client.post(
            reverse("customer:list-create"), {"name": "WEEKLY GROCERIES"}, secure=True
        )
        self.assertContains(duplicate, "already have a shopping list")

    def test_wishlist_cards_have_one_saved_heart_for_visible_and_unlisted_products(self):
        missing_id = self.product.pk + 1000
        response = self.client.get(
            reverse("wishlist-products"), {"ids": f"{self.product.pk},{missing_id}"}
        )
        self.assertContains(response, f'data-wish-product="{self.product.pk}"', count=1)
        self.assertContains(response, f'data-wish-product="{missing_id}"', count=1)
        self.assertContains(response, 'aria-pressed="true"', count=2)
        self.assertContains(response, 'aria-label="Remove Unavailable product from wishlist"')
        self.assertNotContains(response, "data-wish-remove")

    def test_storefront_wishlist_merges_and_removes_product_ids(self):
        url = reverse("customer:wishlist-state")
        product_id = self.product.pk
        guest = Client()
        self.assertContains(guest.get(reverse("storefront-wishlist")), "My wishlist")
        self.assertContains(
            guest.get(reverse("wishlist-products"), {"ids": product_id}),
            f'data-wish-product="{product_id}"',
        )
        self.assertEqual(guest.get(url, secure=True).status_code, 302)
        for _ in range(2):
            response = self.client.post(
                url, {"add": [product_id, product_id]}, content_type="application/json", secure=True
            )
            self.assertEqual(response.json()["products"], [product_id])
        wishlist = self.profile.shopping_lists.get(is_wishlist=True)
        self.assertEqual(wishlist.items.count(), 1)
        response = self.client.post(
            url, {"remove": [product_id]}, content_type="application/json", secure=True
        )
        self.assertEqual(response.json()["products"], [])
        self.assertFalse(wishlist.items.exists())

    def test_product_images_offer_lists_only_to_signed_in_customers(self):
        save_url = reverse("customer:save-product", args=[self.product.pk])
        staff = Client()
        staff.force_login(get_user_model().objects.create_user("clerk", is_staff=True))
        pages = (
            reverse("shop"),
            reverse("product-detail", args=[self.product.pk]),
            reverse("wishlist-products") + f"?ids={self.product.pk}",
        )
        for page in pages:
            with self.subTest(page=page):
                self.assertContains(
                    self.client.get(page, secure=True), f'href="{save_url}"', count=1
                )
                for visitor in (Client(), staff):
                    response = visitor.get(page, secure=True)
                    self.assertNotContains(response, save_url)
                    self.assertContains(response, f'data-wish-product="{self.product.pk}"', count=1)

    def test_list_picker_saves_in_one_press_and_marks_lists_that_have_the_product(self):
        route = reverse("customer:save-product", args=[self.product.pk])
        weekly = self.named_list("Weekly groceries")
        page = self.client.get(route, secure=True)
        self.assertContains(page, f'name="shopping_list" value="{weekly.pk}"', count=1)
        self.assertNotContains(page, "Already saved")
        self.assertFalse(self.profile.shopping_lists.filter(is_wishlist=True).exists())
        self.assertEqual(page.context["form"].initial["variant"], self.variant)
        self.save(weekly, variant=self.variant)
        self.assertEqual(weekly.items.get().quantity, 1)
        self.assertContains(self.client.get(route, secure=True), "Already saved", count=1)

    def test_list_picker_can_create_a_list_and_reuses_an_existing_name(self):
        route = reverse("customer:save-product", args=[self.product.pk])
        for name in ("Party", "PARTY"):
            response = self.client.post(route, {"new_list": name}, secure=True)
            party = self.profile.shopping_lists.get(name="Party")
            self.assertRedirects(
                response,
                reverse("customer:list-detail", args=[party.pk]),
                fetch_redirect_response=False,
            )
        self.assertEqual(party.items.count(), 1)
        for data, error in (
            ({}, "Choose a list or enter a name for a new one."),
            ({"new_list": "Wishlist"}, "Choose a name other than Wishlist."),
        ):
            self.assertContains(self.client.post(route, data, secure=True), error)
        self.assertEqual(self.profile.shopping_lists.count(), 1)

    def test_list_and_entry_actions_require_ownership(self):
        shopping_list = self.named_list("Private list")
        self.save(shopping_list, variant=self.variant, quantity="1")
        item = shopping_list.items.get()
        other = Client()
        other.force_login(self.customer("other").user)
        self.assertEqual(
            other.get(
                reverse("customer:list-detail", args=[shopping_list.pk]), secure=True
            ).status_code,
            404,
        )
        for route in ("list-item-edit", "list-item-remove", "list-item-to-cart"):
            response = other.post(
                reverse(f"customer:{route}", args=[shopping_list.pk, item.pk]), secure=True
            )
            self.assertEqual(response.status_code, 404)
        save_route = reverse("customer:save-product", args=[self.product.pk])
        invalid = other.post(save_route, {"shopping_list": shopping_list.pk}, secure=True)
        self.assertContains(invalid, "Select a valid choice")
        self.assertEqual(shopping_list.items.count(), 1)
        self.assertFalse(CustomerCart.objects.exists())

    def test_bulk_cart_add_reprices_and_skips_unavailable_and_unselected_items(self):
        shopping_list = self.named_list("Milk and fruit")
        self.save(shopping_list, variant=self.variant, quantity="2")
        self.save(shopping_list)
        apples = create_product(
            name="Apples",
            sku="APPLE",
            unit="each",
            stock=1,
            regular_price="50",
            category=self.product.category,
        )
        self.save(shopping_list, product=apples, variant=apples.default_variant, quantity="1")
        set_variant_stock(apples.default_variant, 0)
        route = reverse("customer:list-to-cart", args=[shopping_list.pk])
        response = self.client.post(route, secure=True)
        detail = self.client.get(response["Location"], secure=True)
        self.assertContains(detail, "Choose a product option for Checkout milk")
        self.assertContains(detail, "Apples could not be added")
        self.assertContains(detail, "Out of stock")
        self.assertContains(detail, "Some items were added to your cart")
        self.assertContains(detail, "1 of 3 items in")
        self.assertNotContains(detail, "List added to your cart")
        self.assertEqual(
            CustomerCart.objects.get().items,
            [{"id": f"live-{self.product.pk}:{self.variant.pk}", "quantity": "2"}],
        )
        self.assertEqual(shopping_list.items.count(), 3)

    def test_list_products_and_wishlist_show_ten_per_page(self):
        shopping_list = self.named_list("Weekly shop")
        for index in range(11):
            shopping_list.items.create(
                product=create_product(name=f"Item {index}", category=self.product.category)
            )
        route = reverse("customer:list-detail", args=[shopping_list.pk])
        for page, count in ((1, 10), (2, 1)):
            response = self.client.get(route, {"page": page}, secure=True)
            self.assertEqual(len(response.context["entries"]), count)
            self.assertContains(response, f"Page {page} of 2")
        for name in ("customer:wishlist", "storefront-wishlist"):
            self.assertContains(self.client.get(reverse(name), secure=True), 'data-page-size="10"')

    def test_named_lists_are_paginated_and_can_be_renamed_or_removed(self):
        first = self.named_list("Alphabet list")
        for index in range(12):
            self.profile.shopping_lists.create(name=f"List {index}")
        route = reverse("customer:lists")
        response = self.client.get(route, secure=True)
        self.assertEqual(len(response.context["lists"]), 10)
        self.assertContains(response, "Page 1 of 2")
        self.assertNotContains(self.client.get(route, {"page": 2}, secure=True), "Alphabet list")
        self.client.post(
            reverse("customer:list-rename", args=[first.pk]), {"name": "New list name"}, secure=True
        )
        first.refresh_from_db()
        self.assertEqual(first.name, "New list name")
        self.client.post(reverse("customer:list-delete", args=[first.pk]), secure=True)
        self.assertFalse(self.profile.shopping_lists.filter(pk=first.pk).exists())

    def test_list_cards_preview_products_in_name_order_without_extra_queries(self):
        route = reverse("customer:lists")
        for name in ("Zebra", "apples", "Milk"):
            self.save(self.named_list(name), variant=self.variant, quantity="2")
        self.client.get(route, secure=True)
        with CaptureQueriesContext(connection) as few:
            response = self.client.get(route, secure=True)
        names = [entry.name for entry in response.context["lists"]]
        self.assertEqual(names, sorted(names, key=str.casefold))
        for index in range(5):
            product = create_product(name=f"Item {index}", category=self.product.category)
            for shopping_list in self.profile.shopping_lists.all():
                shopping_list.items.create(product=product)
        with CaptureQueriesContext(connection) as many:
            response = self.client.get(route, secure=True)
        self.assertEqual(len(many), len(few))
        self.assertContains(response, "6 products", count=3)
        for entry in response.context["lists"]:
            self.assertEqual(len(entry.preview), 3)

    def test_quantity_buttons_and_typed_amounts_save_valid_quantities_only(self):
        shopping_list = self.named_list("Weekly shop")
        self.save(shopping_list, variant=self.variant, quantity="2")
        item = shopping_list.items.get()
        route = reverse("customer:list-item-quantity", args=[shopping_list.pk, item.pk])
        for data, expected in (
            ({"quantity": "2", "step": "up"}, 3),
            ({"quantity": "3", "step": "down"}, 2),
            ({"quantity": "1", "step": "down"}, 1),
            ({"quantity": "12"}, 12),
        ):
            response = self.client.post(
                route, data, headers={"accept": "application/json"}, secure=True
            )
            self.assertEqual(response.json(), {"quantity": str(expected)})
            item.refresh_from_db()
            self.assertEqual(item.quantity, expected)
        for bad in ("0", "1.5", "-2", "many"):
            response = self.client.post(
                route, {"quantity": bad}, headers={"accept": "application/json"}, secure=True
            )
            self.assertEqual(response.status_code, 400)
            self.assertTrue(response.json()["error"])
        item.refresh_from_db()
        self.assertEqual(item.quantity, 12)
        other = Client()
        other.force_login(self.customer("other").user)
        self.assertEqual(other.post(route, {"quantity": "5"}, secure=True).status_code, 404)

    def test_list_buttons_return_to_the_page_they_were_pressed_on(self):
        shopping_list = self.named_list("Weekly shop")
        self.save(shopping_list, variant=self.variant, quantity="2")
        detail = reverse("customer:list-detail", args=[shopping_list.pk])
        cart = reverse("customer:list-to-cart", args=[shopping_list.pk])
        lists_page = reverse("customer:lists") + "?page=2"
        for target, expected in (
            (lists_page, lists_page),
            ("https://elsewhere.test/", detail),
            ("//elsewhere.test/", detail),
        ):
            response = self.client.post(cart, {"next": target}, secure=True)
            self.assertRedirects(response, expected, fetch_redirect_response=False)
        # Start from an empty cart so stock covers the whole list.
        CustomerCart.objects.all().delete()
        self.client.post(cart, {"next": lists_page}, secure=True)
        page = self.client.get(lists_page, secure=True)
        self.assertContains(page, "List added to your cart")
        self.assertContains(page, "View cart")
        self.assertNotContains(self.client.get(lists_page, secure=True), "data-list-result")

    def test_create_errors_and_list_pages_show_the_way_back(self):
        shopping_list = self.named_list("Weekly shop")
        duplicate = self.client.post(
            reverse("customer:list-create"), {"name": "weekly SHOP"}, secure=True
        )
        self.assertContains(duplicate, "already have a shopping list")
        self.assertContains(duplicate, 'value="weekly SHOP"')
        lists_url = reverse("customer:lists")
        detail = reverse("customer:list-detail", args=[shopping_list.pk])
        self.assertContains(self.client.get(detail, secure=True), f'href="{lists_url}"')
        for name in ("list-rename", "list-delete"):
            page = self.client.get(
                reverse(f"customer:{name}", args=[shopping_list.pk]), secure=True
            )
            self.assertContains(page, f'href="{detail}"')
            self.assertContains(page, f'href="{lists_url}" aria-current="page"')

    def test_cart_popup_says_when_nothing_was_added(self):
        shopping_list = self.named_list("Weekly shop")
        self.save(shopping_list)
        cart = reverse("customer:list-to-cart", args=[shopping_list.pk])
        page = self.client.get(self.client.post(cart, secure=True)["Location"], secure=True)
        self.assertContains(page, "Nothing was added to your cart")
        self.assertContains(page, "Choose a product option for Checkout milk first.")
        self.assertNotContains(page, "data-list-view-cart")
