"""Tests voor shop.services.reorder.build_cart_items_from_order.

Twee test-klassen (service-laag). View-tests staan in tests_reorder_views.py.
- BuildCartItemsFromOrderTests: service-tests (cart-shape, skip, huidige prijs)
- BuildCartItemsTenantIsolationTests: object-niveau sanity op tweede tenant
- GiftReorderTests: cadeauorder herbestellen (spec 26)
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from orders.tests_services_gift_checkout import GiftCheckoutBase
from products.models import Product, ProductPrice
from shop.services.reorder import build_cart_items_from_order

EXPECTED_KEYS = {
    "product_id",
    "cart_key",
    "name",
    "price",
    "quantity",
    "image",
    "selected_option_ids",
    "options_display",
    "options_total",
    "custom_text",
    "custom_text_fee",
}


class BuildCartItemsFromOrderTests(MadeFlowTestCase):
    """Service-tests met één tenant. Cart-shape, prijs, skip-gedrag."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product_a,
            category=self.price_category,
            price=Decimal("2.50"),
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product_b,
            category=self.price_category,
            price=Decimal("4.00"),
        )

    def _make_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

    def _make_line(
        self,
        order: Order,
        product: Product,
        *,
        quantity: int = 1,
        unit_price: Decimal = Decimal("2.50"),
        selected_options: list[dict[str, object]] | None = None,
        custom_text: str | None = None,
    ) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=unit_price,
            total_price=unit_price * quantity,
            total_tax=Decimal("0.23"),
            tax_rate=Decimal("0.0900"),
            selected_options=selected_options or [],
            custom_text=custom_text,
        )

    def test_reorder_cart_uses_account_discount(self) -> None:
        """COMMIT_4: reorder-cart toont de huidige gekorte prijs voor de klant."""
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        user = User.objects.create(username="reorder-disc@k.nl", email="reorder-disc@k.nl")
        CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
        )
        order = self._make_order()
        self._make_line(order, self.product_a, quantity=1)

        cart_items, _ = build_cart_items_from_order(order)

        item = next(i for i in cart_items if i["product_id"] == self.product_a.id)
        # huidige prijs 2.50 -10% = 2.25 excl -> incl 2.25*1.09 = 2.4525 -> 2.45
        self.assertEqual(item["price"], "2.45")

    def test_happy_path_two_lines(self) -> None:
        """Twee actieve producten, geen varianten: twee cart-items met juiste shape."""
        order = self._make_order()
        self._make_line(order, self.product_a, quantity=2)
        self._make_line(order, self.product_b, quantity=1)

        cart_items, skipped = build_cart_items_from_order(order)

        self.assertEqual(skipped, 0)
        self.assertEqual(len(cart_items), 2)
        for item in cart_items:
            self.assertEqual(set(item.keys()), EXPECTED_KEYS)
        # Eerste item: product_a, qty 2, prijs incl BTW (2.50 * 1.09 = 2.72)
        self.assertEqual(cart_items[0]["product_id"], self.product_a.id)
        self.assertEqual(cart_items[0]["quantity"], 2)
        self.assertEqual(cart_items[0]["price"], "2.72")
        self.assertEqual(cart_items[0]["cart_key"], str(self.product_a.id))
        self.assertEqual(cart_items[0]["selected_option_ids"], [])
        self.assertEqual(cart_items[0]["options_display"], "")
        self.assertEqual(cart_items[0]["options_total"], "0.00")

    def test_skips_deactivated_product(self) -> None:
        """is_active=False product wordt geskipt, skipped_count opgehoogd."""
        order = self._make_order()
        self._make_line(order, self.product_a, quantity=2)
        self.product_b.is_active = False
        self.product_b.save(update_fields=["is_active"])
        self._make_line(order, self.product_b, quantity=1)

        cart_items, skipped = build_cart_items_from_order(order)

        self.assertEqual(len(cart_items), 1)
        self.assertEqual(skipped, 1)
        self.assertEqual(cart_items[0]["product_id"], self.product_a.id)

    def test_skips_deleted_product(self) -> None:
        """Gearchiveerd product (soft-delete) wordt geskipt.

        OrderLine.product is FK met on_delete=PROTECT en zonder null=True, dus
        line.product=None is onmogelijk. "Verwijderd" in MadeFlow = is_archived=True
        via Product.archive(), wat ook is_active op False zet.
        """
        order = self._make_order()
        self._make_line(order, self.product_a, quantity=2)
        self.product_b.archive()
        self._make_line(order, self.product_b, quantity=1)

        cart_items, skipped = build_cart_items_from_order(order)

        self.assertEqual(len(cart_items), 1)
        self.assertEqual(skipped, 1)
        self.assertEqual(cart_items[0]["product_id"], self.product_a.id)

    def test_uses_current_price(self) -> None:
        """Prijsmutatie sinds order-datum: cart-item krijgt huidige prijs."""
        order = self._make_order()
        # Order-line snapshot: unit_price=2.50 excl BTW
        self._make_line(order, self.product_a, quantity=1, unit_price=Decimal("2.50"))
        # Prijs wijzigt na order: 2.50 -> 5.00 excl BTW
        pp = ProductPrice.objects.get(product=self.product_a, category=self.price_category)
        pp.price = Decimal("5.00")
        pp.save(update_fields=["price"])

        cart_items, _ = build_cart_items_from_order(order)

        self.assertEqual(len(cart_items), 1)
        # vat_laag rate is 0.09 -> incl = 5.00 * 1.09 = 5.45
        self.assertEqual(cart_items[0]["price"], "5.45")

    def test_variant_uses_variant_price_not_parent(self) -> None:
        """Herhaalorder van een variant gebruikt de variant-prijs, niet de parent-prijs."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant groot",
            vat_category=self.vat_laag,
            is_active=True,
            parent=self.product_a,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("3.10")
        )
        order = self._make_order()
        self._make_line(order, variant, quantity=1)

        cart_items, _ = build_cart_items_from_order(order)

        self.assertEqual(cart_items[0]["product_id"], variant.id)
        # variant-eigen 3.10 excl * 1.09 = 3.38 (niet parent 2.50 -> 2.72)
        self.assertEqual(cart_items[0]["price"], "3.38")

    def test_variant_inherits_parent_price(self) -> None:
        """Variant zonder eigen prijs erft de parent-prijs bij herhaalorder."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant mini",
            vat_category=self.vat_laag,
            is_active=True,
            parent=self.product_a,
        )
        order = self._make_order()
        self._make_line(order, variant, quantity=1)

        cart_items, _ = build_cart_items_from_order(order)

        self.assertEqual(cart_items[0]["product_id"], variant.id)
        # erft parent 2.50 excl * 1.09 = 2.72
        self.assertEqual(cart_items[0]["price"], "2.72")

    def test_includes_variants_and_options(self) -> None:
        """Order met opties: cart-shape bevat selected_option_ids, options_display, options_total, cart_key met id-suffix."""
        order = self._make_order()
        options = [
            {"id": 1, "name": "Gesneden", "price": "0.50"},
            {"id": 2, "name": "Extra zaden", "price": "0.30"},
        ]
        self._make_line(order, self.product_a, quantity=1, selected_options=options)

        cart_items, _ = build_cart_items_from_order(order)

        item = cart_items[0]
        self.assertEqual(item["selected_option_ids"], [1, 2])
        self.assertEqual(item["options_display"], "Gesneden, Extra zaden")
        self.assertEqual(item["options_total"], "0.80")
        self.assertEqual(item["cart_key"], f"{self.product_a.id}:1,2")

    def test_empty_order(self) -> None:
        """Order zonder lines: lege lijst, skipped_count=0, geen crash."""
        order = self._make_order()

        cart_items, skipped = build_cart_items_from_order(order)

        self.assertEqual(cart_items, [])
        self.assertEqual(skipped, 0)


class BuildCartItemsTenantIsolationTests(TwoTenantTestCase):
    """Service is object-niveau: scoping in caller. Test bevestigt geen tenant-leak."""

    def setUp(self) -> None:
        super().setUp()
        self.product_other = Product.objects.create(
            tenant=self.other_tenant,
            name="Wit brood",
            vat_category=self.other_vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product_other,
            category=self.other_price_category,
            price=Decimal("3.00"),
        )

    def test_tenant_isolation_sanity(self) -> None:
        """Service werkt object-niveau op een order uit een andere tenant.

        Tenant-scoping is verantwoordelijkheid van de caller (view-gate). Deze
        test asserteert dat de service zelf geen impliciete tenant-filter heeft
        en dat een caller met een order uit tenant-B een correct resultaat krijgt.
        Cross-tenant access blokkeren gebeurt in de view, niet hier.
        """
        order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("3.00"),
            total_tax=Decimal("0.27"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_other,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.27"),
            tax_rate=Decimal("0.0900"),
            selected_options=[],
        )

        cart_items, skipped = build_cart_items_from_order(order)

        self.assertEqual(len(cart_items), 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(cart_items[0]["name"], "Wit brood")


class CustomTextReorderTests(MadeFlowTestCase):
    """Reorder service: custom_text kopiëren (silent strip bij conflict).

    COMMIT_9 van PLAN_TEKST_OP_PRODUCT. Klant die 'bestel opnieuw' klikt
    op een order met tekst krijgt nieuwe cart-line met dezelfde tekst,
    fee live uit Product.custom_text_fee. Bij silent-strip (product
    accepteert geen tekst meer, of tekst overschrijdt huidige max) blijft
    de cart-line over zonder tekst.
    """

    def setUp(self) -> None:
        super().setUp()
        from products.models import VatCategory

        vat = VatCategory.objects.filter(tenant=self.tenant).first()
        if vat is None:
            vat = VatCategory.objects.create(
                tenant=self.tenant, slug="laag", name="Laag", rate=Decimal("0.09")
            )
        self.product = Product.objects.create(
            name="Chocoladetaart",
            sku="CT01",
            is_active=True,
            tenant=self.tenant,
            vat_category=vat,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.50"),
        )
        from products.models import ProductPrice

        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("24.50")
        )

    def _make_order_with_text(self, custom_text: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("27.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("27.00"),
            total_price=Decimal("27.00"),
            total_tax=Decimal("2.43"),
            tax_rate=Decimal("0.09"),
            custom_text=custom_text,
            custom_text_fee=Decimal("2.50"),
        )
        return order

    def test_text_copied_when_product_still_allows(self) -> None:
        """allows=True + tekst-lengte OK: tekst + fee komt mee."""
        order = self._make_order_with_text("Voor opa")
        cart_items, skipped = build_cart_items_from_order(order)
        self.assertEqual(skipped, 0)
        self.assertEqual(cart_items[0]["custom_text"], "Voor opa")
        self.assertEqual(cart_items[0]["custom_text_fee"], "2.50")
        self.assertIn("|t=", cart_items[0]["cart_key"])

    def test_text_silently_stripped_when_allows_false(self) -> None:
        """Product allows_custom_text inmiddels False: tekst weg, cart-line blijft."""
        order = self._make_order_with_text("Voor opa")
        self.product.allows_custom_text = False
        self.product.save()
        cart_items, skipped = build_cart_items_from_order(order)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(cart_items), 1)
        self.assertIsNone(cart_items[0]["custom_text"])
        self.assertEqual(cart_items[0]["custom_text_fee"], "0.00")
        self.assertNotIn("|t=", cart_items[0]["cart_key"])

    def test_text_silently_stripped_when_too_long(self) -> None:
        """Tekst overschrijdt effective_max_chars: tekst weg, cart-line blijft."""
        long_text = "x" * 100
        order = self._make_order_with_text(long_text)
        # Default max is 30 op tenant
        cart_items, skipped = build_cart_items_from_order(order)
        self.assertEqual(skipped, 0)
        self.assertIsNone(cart_items[0]["custom_text"])

    def test_no_text_no_fee(self) -> None:
        """OrderLine zonder custom_text: cart-line ook zonder tekst, fee=0."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("24.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("24.50"),
            total_price=Decimal("24.50"),
            total_tax=Decimal("2.20"),
            tax_rate=Decimal("0.09"),
        )
        cart_items, _ = build_cart_items_from_order(order)
        self.assertIsNone(cart_items[0]["custom_text"])
        self.assertEqual(cart_items[0]["custom_text_fee"], "0.00")

    def test_fee_is_live_not_snapshot(self) -> None:
        """Bij reorder: fee komt uit huidige Product, niet uit oude OrderLine snapshot."""
        order = self._make_order_with_text("Sarah")
        self.product.custom_text_fee = Decimal("5.00")  # bakker verhoogde fee
        self.product.save()
        cart_items, _ = build_cart_items_from_order(order)
        # Live fee uit Product, niet de oude 2.50 op OrderLine.
        self.assertEqual(cart_items[0]["custom_text_fee"], "5.00")


class GiftReorderTests(GiftCheckoutBase):
    """Spec 26: herbestellen van een cadeauorder levert nooit een (extra) cadeaubroodje.

    Productbesluit: het cadeau is een eigen verborgen product, alleen via code of
    token. De gratis regel én een los betaald stuk van dat product vallen weg;
    gelijke betaalde regels worden één mandregel tegen de actuele gewone prijs.
    """

    def _gift_order(self) -> Order:
        from orders.services.order_create import OrderLineInput

        order, _token = self._create([OrderLineInput(product_id=self.extra.pk, quantity=2)])
        return order

    def _paid_line(self, order: Order, product: Product, quantity: int, **extra: object) -> None:
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=Decimal("0.80"),
            total_price=Decimal("0.80") * quantity,
            total_tax=Decimal("0.07"),
            tax_rate=Decimal("0.0900"),
            **extra,
        )

    def test_gift_line_and_paid_gift_product_never_reach_cart(self) -> None:
        order = self._gift_order()
        self._paid_line(order, self.gift_product, 1)  # door de balie los aangeslagen

        items, skipped = build_cart_items_from_order(order)

        self.assertEqual([item["product_id"] for item in items], [self.extra.pk])
        self.assertNotIn(self.gift_product.pk, [item["product_id"] for item in items])
        self.assertEqual(skipped, 1)

    def test_duplicate_paid_lines_become_one_cart_line_at_current_price(self) -> None:
        order = self._gift_order()
        self._paid_line(order, self.extra, 3)  # zelfde product, andere (oude) prijs

        items, _skipped = build_cart_items_from_order(order)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["cart_key"], str(self.extra.pk))
        self.assertEqual(items[0]["quantity"], 5)
        self.assertEqual(items[0]["price"], "1.09")  # actuele 1.00 excl, 9% btw

    def test_different_options_or_text_stay_separate(self) -> None:
        order = self._gift_order()
        self._paid_line(order, self.extra, 1, selected_options=[{"id": 7, "name": "Gesneden"}])
        items, _skipped = build_cart_items_from_order(order)
        self.assertEqual(
            sorted(item["cart_key"] for item in items), [str(self.extra.pk), f"{self.extra.pk}:7"]
        )
        self.assertEqual(len({item["cart_key"] for item in items}), len(items))

    def test_gift_order_cart_is_one_query(self) -> None:
        order = self._gift_order()
        with self.assertNumQueries(1):
            build_cart_items_from_order(order, price_lookup={self.extra.pk: Decimal("1.00")})

    def test_plain_order_keeps_behaviour(self) -> None:
        plain = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("1.00"),
        )
        self._paid_line(plain, self.extra, 1)
        items, skipped = build_cart_items_from_order(plain)
        self.assertEqual(([i["product_id"] for i in items], skipped), ([self.extra.pk], 0))
