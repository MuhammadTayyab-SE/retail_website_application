from decimal import Decimal
from uuid import uuid4

from django.core.paginator import Paginator
from django.db import connection
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from catalog.models import Category, Product
from checkout.models import DeliveryPolicy, Order
from tests.catalog_fixtures import create_product


class Home02QARegressionTests(SimpleTestCase):
    def test_home_shop_and_product_pages_share_one_floating_cart(self):
        context = {
            "product": {"pk": 11, "name": "Milk", "quantity": 3, "category_id": 7},
            "page_obj": Paginator([], 25).get_page(1),
            "product_data": {},
        }
        for template in (
            "catalog/home02/home.html",
            "catalog/shop/page.html",
            "catalog/product/page.html",
        ):
            with self.subTest(template=template):
                html = render_to_string(template, context)
                self.assertEqual(html.count('id="rtsb-cart-float-menu"'), 1)
                self.assertEqual(html.count('id="homepage-cart-drawer"'), 1)
                self.assertIn("catalog/home02/snapshot.js?v=", html)

    def test_shop_and_home_share_the_same_navigation_and_search(self):
        home = render_to_string("catalog/home02/snapshot/header.html")
        shop = render_to_string("catalog/shop/header.html")
        self.assertEqual(home.split('<div id="page"', 1)[1], shop.split('<div id="page"', 1)[1])
        self.assertIn('id="dropdownMenuButton1-query"', shop)

    def test_storefront_headers_use_live_navigation_and_cart_tools(self):
        for template in ("catalog/home02/snapshot/header.html", "catalog/shop/header.html"):
            with self.subTest(template=template):
                html = render_to_string(template)
                self.assertEqual(html.count('href="/" data-live-catalogue>Home</a>'), 2)
                self.assertEqual(html.count('href="/shop/" data-live-shop>Shop</a>'), 2)
                self.assertEqual(html.count('aria-label="Open cart"'), 2)
                self.assertEqual(html.count('class="rtsb-cart-icon-num"'), 2)
                self.assertEqual(html.count("data-header-cart-total"), 2)
                self.assertEqual(
                    html.count("<small>My cart</small><b data-header-cart-total>PKR 0.00</b>"), 2
                )
                self.assertEqual(html.count('aria-label="Shera Store home"'), 2)
                for destination in (
                    "/deals/",
                    "/brands/",
                    "/shop/?sort=latest",
                    "/about-us/",
                    "/contact/",
                ):
                    self.assertIn(f'href="{destination}" data-live-shop', html)
                self.assertEqual(html.count('aria-label="Customer account"'), 2)
                self.assertIn('action="/shop/"', html)
                self.assertIn('placeholder="Search groceries, brands and more"', html)
                self.assertIn('href="/wishlist/"', html)
                for placeholder in (
                    "/my-account/",
                    "/compare/",
                    "Hotline Number",
                    "info@example.invalid",
                    "tophead-social",
                ):
                    self.assertNotIn(placeholder, html)

    def test_mobile_menu_links_to_all_categories_below_shop(self):
        html = render_to_string("catalog/home02/snapshot/header.html")
        self.assertIn('<svg viewBox="0 0 24 24" aria-hidden="true">', html)
        self.assertIn('aria-label="Open store menu"', html)
        self.assertIn('<path d="M4 6h16M4 12h16M4 18h16"/></svg>', html)
        self.assertNotIn("</svg> Menu", html)
        self.assertNotIn("storefront-mobile-categories", html)
        mobile_nav = html.split('id="storefront-mobile-menu"', 1)[1]
        self.assertIn('href="/categories/" data-live-shop>Categories</a>', mobile_nav)
        self.assertLess(mobile_nav.index(">Shop</a>"), mobile_nav.index(">Categories</a>"))
        self.assertLess(
            mobile_nav.index(">Categories</a>"), mobile_nav.index(">Deals &amp; Offers</a>")
        )

    def test_category_cards_and_header_options_link_to_shop_by_category_id(self):
        category = Category(pk=21, name="Food & pantry")
        entry = {"category": category, "path": category.name, "product_count": 2}
        href = f'href="{reverse("shop")}?category={category.pk}"'
        for group in ("desktop", "department"):
            with self.subTest(group=group):
                html = render_to_string(
                    "catalog/home02/dynamic/categories.html",
                    {"category_entries": [entry], "category_group": group},
                )
                self.assertIn(href, html)
        header = render_to_string(
            "catalog/home02/snapshot/header.html", {"homepage_categories": [entry]}
        )
        self.assertIn(f"{href} data-live-shop", header)
        self.assertIn(f'action="{reverse("shop")}" role="search"', header)
        self.assertIn('aria-label="Store products" data-shop-filters', header)

    def test_cart_metadata_uses_existing_discount_and_unlocalized_prices(self):
        product = {
            "name": "Milk & cream",
            "description": "<b>Full cream</b>",
            "display_variant": {
                "regular_price": Decimal("390.00"),
                "is_on_sale": True,
                "selling_price": Decimal("195.00"),
                "available_stock": 3,
                "inventory_unit": "each",
            },
        }
        with translation.override("de"):
            html = render_to_string(
                "catalog/home02/dynamic/card-actions.html", {"product": product}
            )
        self.assertIn('data-cart-price="390.00"', html)
        self.assertIn('data-cart-sale-price="195.00"', html)
        self.assertIn('data-cart-stock="3"', html)
        self.assertIn('data-cart-description="&lt;b&gt;Full cream&lt;/b&gt;"', html)

    def test_floating_basket_has_accessible_empty_cart_drawer(self):
        html = render_to_string("catalog/home02/snapshot/overlays.html")
        self.assertIn('aria-controls="homepage-cart-drawer"', html)
        self.assertIn('role="button" tabindex="0"', html)
        self.assertIn('<dialog id="homepage-cart-drawer"', html)
        self.assertIn('aria-label="Close basket"', html)
        self.assertIn("No products in the cart.", html)
        self.assertIn('href="/shop/"', html)
        self.assertIn("Go Shopping", html)
        self.assertIn('href="/checkout/"', html)
        self.assertIn('aria-disabled="true"', html)
        self.assertNotIn("loading-cart", html)

    def test_preview_basket_keeps_count_without_an_unsupported_total(self):
        html = render_to_string("catalog/home02/snapshot/overlays.html")
        self.assertIn('class="rtsb-cart-icon-num"', html)
        self.assertNotIn('class="rtsb-cart-icon-total"', html)
        self.assertNotIn("woocommerce-Price-amount", html)

    def test_search_anchor_contains_results_even_when_search_is_empty(self):
        for query in ("", "zzzz-no-product-qa"):
            with self.subTest(query=query):
                html = render_to_string(
                    "catalog/home02/snapshot/featured-and-sidebar.html",
                    {"query": query, "page_obj": Paginator([], 12).get_page(1)},
                )
                self.assertEqual(html.count('id="products"'), 1)
                results = html.split('id="products"', 1)[1]
                self.assertIn('id="rtsb-container-138192095"', results)
                self.assertNotIn('data-taxonomy="product_cat"', results)
                if query:
                    self.assertIn('class="homepage-results"', results)
                    self.assertIn(
                        "No matching products. Choose another category or search.", results
                    )
                    self.assertIn("Show all products", results)

    def test_sale_spotlight_uses_the_first_product_and_preserves_shop_link(self):
        path = "catalog/home02/snapshot/sale-and-top-rated.html"
        product = {
            "pk": 11,
            "name": "Sale apple",
            "display_variant": {
                "pk": 12,
                "is_on_sale": True,
                "regular_price": Decimal("100.00"),
                "selling_price": Decimal("75.00"),
                "discount_percentage": 25,
                "available_stock": 0,
            },
        }
        other = {
            **product,
            "pk": 21,
            "name": "Sale pear",
            "display_variant": {**product["display_variant"], "pk": 22, "available_stock": 1},
        }
        html = render_to_string(path, {"homepage_sale_products": [product, other]})
        self.assertIn('href="/shop/?sale=sale" data-live-shop>See More', html)
        before_grid, grid = html.split('class="homepage-spotlight-grid"', 1)
        _, spotlight = before_grid.split('class="homepage-spotlight-product"', 1)
        self.assertIn('data-id="live-11:12"', spotlight)
        self.assertIn('data-id="live-21:22"', grid)
        self.assertEqual(html.count('data-id="live-11:12"'), 1)
        self.assertNotIn("swiper-button-next", html)
        self.assertNotIn("swiper-button-prev", html)
        badge, prices = spotlight.split("retail-price-line--wrap", 1)
        self.assertIn("storefront-product-card__stock", badge)
        self.assertNotIn("retail-discount-ticket", prices)
        self.assertLess(prices.index("PKR 75.00"), prices.index("PKR 100.00"))
        self.assertIn("Out of stock", spotlight)
        self.assertNotIn("Add to cart", spotlight)
        self.assertIn("Add to cart", grid)


class DiscountTicketTemplateTests(SimpleTestCase):
    def test_explicit_discount_renders_without_a_product(self):
        html = render_to_string("catalog/home02/dynamic/discount-ticket.html", {"discount": 43})
        self.assertIn("-43%", html)

    def test_database_discount_renders_without_an_explicit_discount(self):
        html = render_to_string(
            "catalog/home02/dynamic/discount-ticket.html",
            {"product": {"display_variant": {"discount_percentage": 50}}},
        )
        self.assertIn("-50%", html)


@override_settings(ALLOWED_HOSTS=["testserver"])
class Home02DatabaseTests(TestCase):
    def setUp(self):
        self.parent = Category.objects.create(name="Live food", is_parent_category=True)
        self.category = Category.objects.create(name="Live fruit", parent=self.parent)

    def test_categories_counts_and_ancestor_visibility(self):
        product = create_product(name="Live apple", category=self.category, unit="each")
        response = self.client.get(reverse("home"))
        counts = {
            entry["category"].pk: entry["product_count"]
            for entry in response.context["homepage_categories"]
        }
        self.assertEqual(counts, {self.parent.pk: 1})
        self.assertEqual(
            [entry["category"].pk for entry in response.context["homepage_top_categories"]],
            [self.category.pk],
        )
        self.assertEqual(response.context["featured_products"], [product])
        self.assertContains(response, f"/shop/?category={self.parent.pk}")
        self.assertContains(response, f"/shop/?category={self.category.pk}")
        Category.objects.filter(pk=self.parent.pk).update(is_active=False)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["homepage_categories"], [])
        self.assertEqual(response.context["featured_products"], [])
        self.assertNotContains(response, "Live apple")

    def test_home_lists_only_populated_category_endpoints_in_position_order(self):
        create_product(name="Live apple", category=self.category)
        other = Category.objects.create(name="Earlier by name", position=1)
        create_product(name="Live rice", category=other)
        Category.objects.create(name="Empty department")

        response = self.client.get(reverse("home"))
        self.assertEqual(
            response.context["homepage_category_section_urls"],
            [reverse("homepage-category-section", args=[root.pk]) for root in (self.parent, other)],
        )
        self.assertNotContains(response, 'class="homepage-category-section"')
        filtered = self.client.get(reverse("home"), {"q": "apple"})
        self.assertEqual(filtered.context["homepage_category_section_urls"], [])

    def section_rows(self, response):
        return [
            (row["category"], [product.name for product in row["products"]])
            for row in response.context["rows"]
        ]

    def test_category_section_shows_one_unnamed_row_per_child_category(self):
        rice = Category.objects.create(name="Live rice", parent=self.parent, position=2)
        oil = Category.objects.create(name="Live oil", parent=self.parent, position=1)
        Category.objects.create(name="Live empty", parent=self.parent)
        hidden = Category.objects.create(name="Live hidden", parent=self.parent, is_active=False)
        create_product(name="Basmati", category=rice)
        create_product(name="Sunflower", category=oil)
        olive = Category.objects.create(name="Live olive oil", parent=oil)
        create_product(name="Extra virgin", category=olive)
        # Products saved before their category became a parent stay on that parent.
        gift = create_product(name="Gift box", category=rice)
        Product.objects.filter(pk=gift.pk).update(category=self.parent)
        create_product(name="Secret", category=hidden)

        response = self.client.get(reverse("homepage-category-section", args=[self.parent.pk]))
        self.assertEqual(
            self.section_rows(response),
            [
                (oil, ["Extra virgin", "Sunflower"]),
                (rice, ["Basmati"]),
                (self.parent, ["Gift box"]),
            ],
        )
        html = response.content.decode()
        self.assertEqual(html.count("<h2"), 1)
        self.assertEqual(html.count("rtsb-carousel-slider"), 3)
        self.assertInHTML(
            f'<h2 id="homepage-category-{self.parent.pk}" class="entry-title">Live food</h2>', html
        )
        self.assertNotContains(response, "Secret")

    def test_category_section_counts_a_product_with_several_variants_once(self):
        for index in range(12):
            product = create_product(name=f"Apple {index:02}", category=self.category)
            product.variants.create(sku=f"SECOND-{index}", regular_price=Decimal("5"))
        response = self.client.get(reverse("homepage-category-section", args=[self.parent.pk]))
        self.assertEqual(
            self.section_rows(response),
            [(self.category, [f"Apple {index:02}" for index in range(12)])],
        )

    def test_category_section_queries_do_not_grow_with_rows(self):
        url = reverse("homepage-category-section", args=[self.parent.pk])
        create_product(name="Apple", category=self.category)
        with CaptureQueriesContext(connection) as one_row:
            self.client.get(url)
        for index in range(4):
            child = Category.objects.create(name=f"Child {index}", parent=self.parent)
            create_product(name=f"Item {index}", category=child)
        with CaptureQueriesContext(connection) as five_rows:
            response = self.client.get(url)
        self.assertEqual(len(response.context["rows"]), 5)
        self.assertEqual(len(five_rows), len(one_row))

    def test_category_section_limits_visible_descendant_products(self):
        child = Category.objects.create(name="Live citrus", parent=self.category)
        products = [
            create_product(name=f"Citrus {index:02}", category=child) for index in range(25)
        ]
        create_product(name="Citrus hidden", category=child, is_active=False)
        outside = Category.objects.create(name="Outside department")
        create_product(name="Outside product", category=outside)

        url = reverse("homepage-category-section", args=[self.parent.pk])
        response = self.client.get(url)
        self.assertEqual(
            self.section_rows(response),
            [(self.category, [product.name for product in products[:12]])],
        )
        self.assertContains(response, f"/shop/?category={self.parent.pk}")
        self.assertNotContains(response, "swiper-button-next")
        self.assertNotContains(response, "Outside product")
        self.assertNotContains(response, "Citrus hidden")
        Category.objects.filter(pk=self.parent.pk).update(is_active=False)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_sale_uses_existing_price_and_stock_rules(self):
        sale = create_product(
            name="Live sale apple",
            category=self.category,
            unit="each",
            regular_price=Decimal("10.01"),
            is_on_sale=True,
            sale_price="5.01",
            stock=0,
        )
        create_product(name="Live regular pear", category=self.category, unit="each")
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["homepage_sale_products"], [sale])
        self.assertContains(response, "PKR 5.01")
        self.assertContains(response, "PKR 10.01")
        self.assertContains(response, "-49.95%")
        self.assertNotContains(response, 'aria-label="Add Live sale apple to cart"')

    def test_trending_uses_newest_products_and_collections_are_bounded(self):
        products = [
            create_product(name=f"Live item {i:02}", category=self.category, unit="each")
            for i in range(15)
        ]
        Product.objects.filter(pk=products[0].pk).update(created_at=None)
        response = self.client.get(reverse("home"))
        self.assertEqual(len(response.context["featured_products"]), 15)
        self.assertEqual(
            [product.pk for product in response.context["trending_products"]],
            [product.pk for product in reversed(products[-6:])],
        )
        self.assertEqual(response.context["homepage_sale_products"], [])
        self.assertContains(response, "There are no active sale products.")

    def test_sale_section_never_fills_empty_slots_with_regular_products(self):
        sale = create_product(
            name="Sale first",
            category=self.category,
            unit="each",
            is_on_sale=True,
            regular_price="100.00",
            sale_price="75.00",
        )
        for i in range(8):
            create_product(name=f"Regular {i}", category=self.category, unit="each")
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["homepage_sale_products"], [sale])
        sale_html = response.content.decode().split('data-id="6acfb28"', 1)[1]
        sale_html = sale_html.split('data-id="4f77f4f"', 1)[1]
        for i in range(8):
            self.assertNotIn(f"Regular {i}", sale_html)

    def test_category_search_and_old_bookmarks_use_current_home02(self):
        apple = create_product(
            name="Live apple", category=self.category, unit="each", sku="APPLE-1"
        )
        other = Category.objects.create(name="Other live category")
        create_product(name="Live rice", category=other, unit="each")
        response = self.client.get(reverse("home"), {"category": self.parent.pk, "q": "apple-1"})
        self.assertEqual(response.context["featured_products"], [apple])
        self.assertContains(response, 'id="homepage-hero-slider"')
        self.assertNotContains(response, "Good things")
        self.assertNotContains(response, 'href="/catalogue/')
        self.assertNotContains(response, "Live rice")
        bookmark = self.client.get(reverse("storefront-catalogue"), {"category": self.category.pk})
        self.assertRedirects(
            bookmark,
            f"/?category={self.category.pk}#rtsb-container-138192095",
            fetch_redirect_response=False,
        )

    def test_invalid_or_hidden_category_has_empty_results(self):
        create_product(name="Live apple", category=self.category, unit="each")
        for value in ["invalid", "9" * 100, "999999"]:
            response = self.client.get(reverse("home"), {"category": value})
            self.assertTrue(response.context["invalid_category"])
            self.assertEqual(response.context["featured_products"], [])
            self.assertContains(response, "That category is unavailable.")

    def test_more_to_explore_uses_bounded_unique_visible_database_products(self):
        products = [
            create_product(name=f"Random candidate {i}", category=self.category, unit="each")
            for i in range(8)
        ]
        hidden_category = Category.objects.create(name="Hidden random category", is_active=False)
        create_product(name="Hidden random product", category=hidden_category, unit="each")
        response = self.client.get(reverse("home"))
        selected = response.context["homepage_more_products"]
        selected_ids = {product.pk for product in selected}
        self.assertEqual(len(selected), 5)
        self.assertEqual(len(selected_ids), 5)
        self.assertTrue(selected_ids.issubset({product.pk for product in products}))
        filtered = self.client.get(reverse("home"), {"q": "Random candidate 0"})
        self.assertEqual(filtered.context["homepage_more_products"], [products[0]])

    def test_service_promises_follow_the_store_rules(self):
        DeliveryPolicy.objects.update_or_create(
            pk=1, defaults={"delivery_enabled": True, "free_delivery_threshold": 5000}
        )
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Orders of PKR 5,000 or more")
        for promise in ("$50", "24/7", "24 hours a day", "Any Time Return", "Top Rated"):
            self.assertNotContains(response, promise)
        DeliveryPolicy.objects.update(free_delivery_threshold=None)
        self.assertNotContains(self.client.get(reverse("home")), "Free Delivery")

    def test_homepage_top_categories_exclude_parent_groups(self):
        product = create_product(name="Nested product", category=self.category, unit="each")
        response = self.client.get(reverse("home"))
        self.assertEqual(
            [entry["category"].pk for entry in response.context["homepage_categories"]],
            [self.parent.pk],
        )
        self.assertEqual(response.context["featured_products"], [product])
        self.assertEqual(response.context["featured_products"][0].homepage_category, self.parent)
        self.assertContains(response, "Live fruit")
        self.assertNotContains(response, ">Home 01</a>")
        self.assertNotContains(response, ">Home 02</a>")
        self.assertContains(
            response, '<a href="/" data-live-catalogue aria-current="page">Home</a>', count=2
        )
        filtered = self.client.get(reverse("home"), {"category": self.parent.pk})
        self.assertEqual(filtered.context["featured_products"], [product])

    def test_best_selling_ranks_visible_products_by_real_orders_and_respects_search(self):
        products = [
            create_product(
                name=f"Best candidate {i}",
                category=self.category,
                unit="each",
                regular_price=100 + i,
                stock=5,
            )
            for i in range(7)
        ]
        hidden = create_product(
            name="Hidden candidate", category=self.category, unit="each", is_active=False
        )
        self.assertNotContains(self.client.get(reverse("home")), "Best Selling")

        def sell(product, orders, status="delivered"):
            for _ in range(orders):
                order = Order.objects.create(
                    idempotency_key=uuid4(),
                    browser_owner=uuid4(),
                    request_fingerprint="test",
                    contact={},
                    address={},
                    payment_method="cod",
                    status=status,
                )
                order.items.create(
                    product=product,
                    name=product.name,
                    quantity=1,
                    regular_price=100,
                    unit_price=100,
                    line_total=100,
                )

        for number in range(1, 7):
            sell(products[number], number)
        sell(products[0], 8, status="returned")
        sell(hidden, 9)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["best_selling_products"], products[6:1:-1])
        self.assertContains(response, "Best Selling")
        self.assertContains(response, 'data-id="live-')
        best_selling_html = render_to_string(
            "catalog/home02/dynamic/best-selling.html",
            {"best_selling_products": response.context["best_selling_products"]},
        )
        self.assertNotIn("delicious-lays-potato-chips-classic-8-oz-bag", best_selling_html)
        self.assertEqual(best_selling_html.count('data-id="live-'), 5)
        filtered = self.client.get(reverse("home"), {"q": "Best candidate 6"})
        self.assertEqual(filtered.context["best_selling_products"], [products[6]])
        empty = self.client.get(reverse("home"), {"category": "999999"})
        self.assertEqual(empty.context["best_selling_products"], [])

    def test_home_orders_parents_then_their_categories_by_number_then_name(self):
        self.parent.position = 2
        self.parent.save()
        first = Category.objects.create(name="Zebra goods", is_parent_category=True, position=1)
        tied = Category.objects.create(name="Bakery", is_parent_category=True, position=2)
        # Created out of order; "apple" proves that tied names ignore letter case.
        for name, parent, position in (
            ("Third", first, 3),
            ("Walnut", first, 2),
            ("apple", first, 2),
            ("Last by letter", first, 1),
            ("Bread", tied, 1),
        ):
            category = Category.objects.create(name=name, parent=parent, position=position)
            if name != "Third":
                create_product(name=f"{name} item", category=category)
        create_product(name="Live apple", category=self.category)

        home = self.client.get(reverse("home"))
        self.assertEqual(
            home.context["homepage_category_section_urls"],
            [
                reverse("homepage-category-section", args=[parent.pk])
                for parent in (first, tied, self.parent)
            ],
        )
        expected = ["Last by letter", "apple", "Walnut"]
        # Six cards fit every category here, so the empty one keeps its numbered place too.
        self.assertEqual(
            [entry["category"].name for entry in home.context["homepage_top_categories"]],
            [*expected, "Third", "Bread", "Live fruit"],
        )
        for context_name in ("homepage_categories", "homepage_departments"):
            self.assertEqual(
                [entry["category"] for entry in home.context[context_name]],
                [first, tied, self.parent],
            )
        section = self.client.get(reverse("homepage-category-section", args=[first.pk]))
        self.assertEqual([row["category"].name for row in section.context["rows"]], expected)

    def test_footer_quick_links_follow_the_category_order(self):
        for index in range(9):
            Category.objects.create(name=f"Aisle {index}", position=9 - index)
        home = self.client.get(reverse("home"))
        order = [entry["category"] for entry in home.context["footer_categories"]]
        links = home.context["quick_links"]
        self.assertEqual(len(links), 6)
        self.assertEqual(links, sorted(links, key=order.index))

    def test_top_category_cards_are_bounded_and_prioritize_populated_categories(self):
        for i in range(8):
            Category.objects.create(name=f"Empty category {i}")
        create_product(name="Visible fruit", category=self.category, unit="each")
        response = self.client.get(reverse("home"))
        cards = response.context["homepage_top_categories"]
        self.assertEqual(len(cards), 6)
        populated = [entry for entry in cards if entry["product_count"]]
        self.assertEqual([entry["category"] for entry in populated], [self.category])
        self.assertNotIn(self.parent, [entry["category"] for entry in cards])
