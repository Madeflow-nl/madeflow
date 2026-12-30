"""Golden file tests voor de order-totaal berekening.

Regressie-vangnet voor Tier 2.8 (orders/models split) en Tier 3.1
(recipes rebuild): de snapshots leggen de huidige productie-berekeningen
1:1 vast, zodat elke toekomstige refactor ze identiek moet reproduceren.

Dekt:
- Mixed BTW-tarieven (9% + 21%) in een enkele order
- Regular rounding en twee ROUND_HALF_EVEN boundary cases
- ProductOption price_adjustment pad
- free_shipping_threshold onder de drempel (shipping toegevoegd)
- free_shipping_threshold exact op de drempel (shipping vervalt, >= grens)
- VAT 0% producten (bv. cadeaubonnen)

Elke test maakt eigen producten en roept ``create_order`` end-to-end aan
zodat de hele pipeline (price lookup, VAT resolve, options, shipping line
insert, order.recalculate_totals) gedekt is.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductOption, ProductPrice, VatCategory
from tests.golden import assert_golden


class OrderTotalGoldenTests(MadeFlowTestCase):
    """Golden tests voor de order-totaal pipeline via ``create_order``."""

    DELIVERY_DATE = date(2026, 12, 31)
    SHIPPING_ADDRESS: dict[str, Any] = {
        "shipping_name": "Test Ontvanger",
        "shipping_address_1": "Teststraat 1",
        "shipping_postcode": "1000AA",
        "shipping_city": "Amsterdam",
        "shipping_country": "NL",
    }

    def setUp(self) -> None:
        super().setUp()
        # 'laag' (9%) en 'hoog' (21%) worden aangemaakt door products
        # migration 0002_create_defaults. 'nul' bestaat niet by default.
        self.vat_hoog = VatCategory.objects.get(tenant=self.tenant, slug="hoog")
        self.vat_nul = VatCategory.objects.create(
            tenant=self.tenant,
            name="Nul",
            slug="nul",
            rate=Decimal("0.00"),
        )

    def _make_product(
        self,
        name: str,
        sku: str,
        vat: VatCategory,
        price: Decimal,
        is_shipping_fee: bool = False,
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            sku=sku,
            vat_category=vat,
            is_shipping_fee=is_shipping_fee,
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=price,
            is_available=True,
        )
        return product

    def _snapshot(self, order: Order) -> dict[str, Any]:
        # refresh_from_db() zodat order.total en order.total_tax de
        # gekwantiseerde DB-waarden tonen (decimal_places=2), niet de raw
        # Sum()-aggregaat precisie die recalculate_totals in-memory laat
        # staan na save().
        # unit_price: storage is 6-decimal sinds ADR-0006; snapshot rapporteert
        # display-vorm (2-decimal) zodat goldens stabiel blijven en niet bij
        # elke precisie-uitbreiding hoeven te updaten.
        from pricing.utils import quantize_for_display

        order.refresh_from_db()
        return {
            "order_total": order.total,
            "order_total_tax": order.total_tax,
            "lines": [
                {
                    "product_name": line.product.name if line.product else "",
                    "quantity": line.quantity,
                    "unit_price": quantize_for_display(line.unit_price),
                    "total_price": line.total_price,
                    "total_tax": line.total_tax,
                    "tax_rate": line.tax_rate,
                    # selected_options heeft 'id' en 'lijst_id' velden die
                    # auto-increment zijn en dus environment-afhankelijk (SQLite vs
                    # PG test DB met andere sequence: lijst_id 1 tegen 700 in de CI
                    # van 29 nov 2026). Strip ze zodat de snapshot alleen de
                    # semantische velden (name, price, lijst) bevat.
                    "selected_options": [
                        {k: v for k, v in opt.items() if k not in ("id", "lijst_id")}
                        for opt in (line.selected_options or [])
                    ],
                }
                for line in order.lines.order_by("id")
            ],
        }

    # ------------------------------------------------------------------
    # 1. Counter basic: mixed BTW + regular rounding + HALF_EVEN edges
    # ------------------------------------------------------------------

    def test_counter_basic(self) -> None:
        """Mixed BTW met twee ROUND_HALF_EVEN boundary cases.

        - Brood Volkoren: 2 x 3.50, 9% -> tax exact 0.63
        - Taart Appel: 1 x 12.50, 21% -> tax 2.6250 -> HALF_EVEN -> 2.62
        - Koekje: 7 x 0.85, 9% -> 5.95 -> tax 0.5355 -> 0.54 (normal)
        - Beschuit: 5 x 0.50, 9% -> 2.50 -> tax 0.2250 -> HALF_EVEN -> 0.22
        """
        brood = self._make_product("Brood Volkoren", "BROOD-VK", self.vat_laag, Decimal("3.50"))
        taart = self._make_product("Taart Appel", "TAART-AP", self.vat_hoog, Decimal("12.50"))
        koekje = self._make_product("Koekje", "KOEK-01", self.vat_laag, Decimal("0.85"))
        beschuit = self._make_product("Beschuit", "BESC-01", self.vat_laag, Decimal("0.50"))

        order, _ = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(product_id=brood.id, quantity=2),
                OrderLineInput(product_id=taart.id, quantity=1),
                OrderLineInput(product_id=koekje.id, quantity=7),
                OrderLineInput(product_id=beschuit.id, quantity=5),
            ],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        assert_golden("order_total_counter_basic", self._snapshot(order))

    # ------------------------------------------------------------------
    # 2. ProductOption pad
    # ------------------------------------------------------------------

    def test_counter_with_product_options(self) -> None:
        """ProductOption price_adjustment path, 2 opties op 1 product.

        Brood Wit (9%, 3.00) + Gesneden (+0.30) + Dubbel verpakt (+0.25), qty 3.
        unit_price = 3.55, total_price = 10.65, total_tax = 0.9585 -> 0.96.
        selected_options snapshot moet beide opties bevatten met hun prijs.
        """
        brood_wit = self._make_product("Brood Wit", "BROOD-WT", self.vat_laag, Decimal("3.00"))
        gesneden = ProductOption.objects.create(
            product=brood_wit,
            name="Gesneden",
            price_adjustment=Decimal("0.30"),
        )
        dubbel_verpakt = ProductOption.objects.create(
            product=brood_wit,
            name="Dubbel verpakt",
            price_adjustment=Decimal("0.25"),
        )

        order, _ = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(
                    product_id=brood_wit.id,
                    quantity=3,
                    selected_option_ids=[gesneden.id, dubbel_verpakt.id],
                ),
            ],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        assert_golden("order_total_with_product_options", self._snapshot(order))

    # ------------------------------------------------------------------
    # 3. Delivery met shipping toegepast (onder free_shipping_threshold)
    # ------------------------------------------------------------------

    def test_delivery_shipping_applied_below_threshold(self) -> None:
        """Shipping fee toegevoegd omdat subtotal_incl < threshold.

        Threshold: 10.90. Order: 1x brood @ 1.00 excl, 9% BTW -> incl 1.09.
        Shipping product (21%, 5.00 excl) wordt toegevoegd -> incl 6.05.
        Order totaal: 1.09 + 6.05 = 7.14. Totale tax: 0.09 + 1.05 = 1.14.
        """
        self.tenant.free_shipping_threshold = Decimal("10.90")
        self.tenant.save(update_fields=["free_shipping_threshold"])

        brood = self._make_product("Brood Klein", "BROOD-KL", self.vat_laag, Decimal("1.00"))
        self._make_product(
            "Verzendkosten",
            "SHIPPING",
            self.vat_hoog,
            Decimal("5.00"),
            is_shipping_fee=True,
        )

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=brood.id, quantity=1)],
            fulfilment_type="delivery",
            payment_method="cod",
            tenant=self.tenant,
            delivery_date=self.DELIVERY_DATE,
            shipping_address=self.SHIPPING_ADDRESS,
        )
        assert_golden("order_total_delivery_shipping_applied", self._snapshot(order))

    # ------------------------------------------------------------------
    # 4. Delivery met shipping vrij EXACT op de threshold grens (>=)
    # ------------------------------------------------------------------

    def test_delivery_shipping_free_at_exact_threshold(self) -> None:
        """Subtotal_incl is EXACT gelijk aan threshold: shipping vervalt.

        Test de ``>=`` grens in order_create.py:505. Als iemand in een
        refactor ``>`` maakt, breekt deze test en krijgt een at-threshold
        order stil ineens shipping fee erbij.

        Threshold: 10.90. Order: 1x brood @ 10.00 excl, 9% BTW.
        Line total: 10.00 + 0.90 = 10.90 incl. 10.90 >= 10.90 -> geen shipping.
        """
        self.tenant.free_shipping_threshold = Decimal("10.90")
        self.tenant.save(update_fields=["free_shipping_threshold"])

        brood = self._make_product("Brood Groot", "BROOD-GR", self.vat_laag, Decimal("10.00"))
        # Shipping product moet bestaan (anders raise in _get_shipping_product),
        # ook al wordt ie niet toegevoegd aan de order.
        self._make_product(
            "Verzendkosten",
            "SHIPPING",
            self.vat_hoog,
            Decimal("5.00"),
            is_shipping_fee=True,
        )

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=brood.id, quantity=1)],
            fulfilment_type="delivery",
            payment_method="cod",
            tenant=self.tenant,
            delivery_date=self.DELIVERY_DATE,
            shipping_address=self.SHIPPING_ADDRESS,
        )
        assert_golden(
            "order_total_delivery_shipping_free_at_threshold",
            self._snapshot(order),
        )

    # ------------------------------------------------------------------
    # 5. VAT 0% (bv. cadeaubon)
    # ------------------------------------------------------------------

    def test_counter_zero_vat(self) -> None:
        """Product met 0% BTW (bv. cadeaubon): total_tax moet exact 0.00 zijn.

        Cadeaubon: 2 x 25.00, 0% -> total_price=50.00, total_tax=0.00.
        order.total = 50.00, order.total_tax = 0.00.
        """
        cadeaubon = self._make_product("Cadeaubon", "BON-25", self.vat_nul, Decimal("25.00"))

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=cadeaubon.id, quantity=2)],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        assert_golden("order_total_counter_zero_vat", self._snapshot(order))
