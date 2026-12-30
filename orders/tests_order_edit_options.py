"""Tests voor add_order_line met product-opties (COMMIT_2a kassa-upselling).

add_order_line moet optie-regels EXACT zo bouwen als create_order (zelfde bron:
``_resolve_selected_options``), zodat webshop en kassa-upsell per constructie
dezelfde prijzen, btw en snapshots geven. De merge-key omvat de optie-snapshot:
"gesneden" en "ongesneden" smelten nooit samen.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_edit import OrderEditService
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductOptionPrice,
    ProductPrice,
)


class _OptionTestBase(MadeFlowTestCase):
    """Gedeelde fixtures: brood 3.50 retail + optie 'Gesneden' (+0.50)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.gesneden = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self.service = OrderEditService()

    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )


class AddOrderLineOptionTests(_OptionTestBase):
    """add_order_line met selected_option_ids: prijs, snapshot en merge."""

    def test_option_line_matches_create_order(self) -> None:
        """Kroon-test: add_order_line bouwt een optie-regel exact als create_order."""
        webshop_order, _token = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(
                    product_id=self.product.id,
                    quantity=2,
                    selected_option_ids=[self.gesneden.id],
                )
            ],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=self.price_category.slug,
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
        )
        webshop_line = webshop_order.lines.get()

        kassa_order = self._order()
        result = self.service.add_order_line(
            kassa_order, self.product.id, 2, selected_option_ids=[self.gesneden.id]
        )
        kassa_line = OrderLine.objects.get(id=result["line"]["id"])

        self.assertEqual(kassa_line.unit_price, webshop_line.unit_price)
        self.assertEqual(kassa_line.total_price, webshop_line.total_price)
        self.assertEqual(kassa_line.total_tax, webshop_line.total_tax)
        self.assertEqual(kassa_line.tax_rate, webshop_line.tax_rate)
        self.assertEqual(kassa_line.selected_options, webshop_line.selected_options)
        self.assertEqual(kassa_line.unit_price_incl, webshop_line.unit_price_incl)

    def test_option_snapshot_and_price(self) -> None:
        """Optie-toeslag in unit_price; snapshot met name/price/price_incl (B2C)."""
        order = self._order()
        result = self.service.add_order_line(
            order, self.product.id, 1, selected_option_ids=[self.gesneden.id]
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("4.00"))  # 3.50 + 0.50
        self.assertEqual(len(line.selected_options), 1)
        snapshot = line.selected_options[0]
        self.assertEqual(snapshot["name"], "Gesneden")
        self.assertEqual(snapshot["price"], "0.50")
        self.assertEqual(snapshot["price_incl"], "0.55")  # 0.50 * 1.09
        # ADR-0006: incl-snapshot blijft de kale productprijs (opties apart).
        self.assertEqual(line.unit_price_incl, Decimal("3.82"))  # 3.50 * 1.09 afgerond

    def test_merge_same_option_increments_quantity(self) -> None:
        """Zelfde product + zelfde optie twee keer -> een regel, aantallen opgeteld."""
        order = self._order()
        self.service.add_order_line(
            order, self.product.id, 1, selected_option_ids=[self.gesneden.id]
        )
        self.service.add_order_line(
            order, self.product.id, 2, selected_option_ids=[self.gesneden.id]
        )
        self.assertEqual(order.lines.count(), 1)
        line = order.lines.get()
        self.assertEqual(line.quantity, 3)
        self.assertEqual(line.unit_price, Decimal("4.00"))

    def test_no_merge_for_different_options_with_same_price(self) -> None:
        """Verschillende opties met toevallig dezelfde prijs -> twee regels."""
        donker = ProductOption.objects.create(
            product=self.product, name="Extra donker", price_adjustment=Decimal("0.50")
        )
        order = self._order()
        self.service.add_order_line(
            order, self.product.id, 1, selected_option_ids=[self.gesneden.id]
        )
        self.service.add_order_line(order, self.product.id, 1, selected_option_ids=[donker.id])
        self.assertEqual(order.lines.count(), 2)

    def test_no_merge_between_optionless_and_optioned(self) -> None:
        """Gratis optie (zelfde unit_price als kale regel) -> toch aparte regel."""
        gratis = ProductOption.objects.create(
            product=self.product, name="In tweeen", price_adjustment=Decimal("0.00")
        )
        order = self._order()
        self.service.add_order_line(order, self.product.id, 1)
        self.service.add_order_line(order, self.product.id, 1, selected_option_ids=[gratis.id])
        self.assertEqual(order.lines.count(), 2)

    def test_optionless_behaviour_unchanged(self) -> None:
        """Regressie: zonder opties identiek aan het oude gedrag, snapshot leeg."""
        order = self._order()
        result = self.service.add_order_line(order, self.product.id, 2)
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("3.50"))
        self.assertEqual(line.total_price, Decimal("7.01"))  # zelfde als bestaande test
        self.assertEqual(line.selected_options, [])
        # En de merge op een kale regel blijft werken.
        self.service.add_order_line(order, self.product.id, 1)
        self.assertEqual(order.lines.count(), 1)
        self.assertEqual(order.lines.get().quantity, 3)

    def test_option_unavailable_for_category_fails_closed(self) -> None:
        """Optie expliciet uit voor de categorie -> ValueError, geen regel."""
        ProductOptionPrice.objects.create(
            option=self.gesneden, category=self.price_category, is_available=False
        )
        order = self._order()
        with self.assertRaises(ValueError):
            self.service.add_order_line(
                order, self.product.id, 1, selected_option_ids=[self.gesneden.id]
            )
        self.assertEqual(order.lines.count(), 0)

    def test_unknown_option_id_ignored_like_create_order(self) -> None:
        """Onbekende optie-ids vallen stil weg (zelfde gedrag als create_order)."""
        order = self._order()
        result = self.service.add_order_line(
            order, self.product.id, 1, selected_option_ids=[999999]
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.selected_options, [])
        self.assertEqual(line.unit_price, Decimal("3.50"))


class AddOrderLineOptionB2BTests(_OptionTestBase):
    """Optieprijs per prijscategorie (B2B-rij overschrijft de basis-meerprijs)."""

    def setUp(self) -> None:
        super().setUp()
        self.horeca = PriceCategory.objects.create(
            tenant=self.tenant, name="Horeca", slug="horeca", display_incl_vat=False
        )
        ProductPrice.objects.create(
            product=self.product, category=self.horeca, price=Decimal("3.00")
        )
        ProductOptionPrice.objects.create(
            option=self.gesneden, category=self.horeca, price_adjustment=Decimal("0.40")
        )
        self.customer.price_category = self.horeca
        self.customer.save(update_fields=["price_category"])

    def test_b2b_option_price_and_no_incl_snapshot(self) -> None:
        order = self._order()
        result = self.service.add_order_line(
            order, self.product.id, 1, selected_option_ids=[self.gesneden.id]
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("3.40"))  # 3.00 + 0.40 horeca-meerprijs
        self.assertIsNone(line.unit_price_incl)
        self.assertEqual(len(line.selected_options), 1)
        self.assertNotIn("price_incl", line.selected_options[0])
        self.assertEqual(line.selected_options[0]["price"], "0.40")
