"""Tests: verzendkosten-regel met 0,00 weglaten uit de pakbon.

Gedrag gebouwd in ``drop_zero_shipping_lines`` + ``build_packing_slip_context``
(``orders/packing_slip_context.py``). Een verzendkosten-regel (Product met
``is_shipping_fee=True``) verdwijnt van de pakbon als het bedrag 0,00 is, en
blijft staan bij een bedrag > 0. De totalen worden na de filter herleid.

Aparte module zodat ``orders/tests_packing_slip.py`` (worklist-file) niet groeit.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.packing_slip_context import (
    build_packing_slip_context,
    drop_zero_shipping_lines,
    shipping_label,
)
from products.models import Product


class PackingSlipShippingFilterTests(MadeFlowTestCase):
    """Verzendkosten 0,00 verbergen op de pakbon, > 0 tonen, totalen kloppen."""

    def setUp(self) -> None:
        super().setUp()
        self.bread = Product.objects.create(
            tenant=self.tenant, name="Volkoren desembrood", sku="BROOD-001", is_active=True
        )
        self.shipping = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-001",
            is_active=True,
            is_shipping_fee=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            order_date=timezone.now(),
            status="processing",
            total=Decimal("0.00"),
        )

    def _add_line(self, product: Product, quantity: int, amount: Decimal) -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=quantity,
            unit_price=amount,
            total_price=amount * quantity,
        )

    def _build_context(self) -> dict[str, Any]:
        """Bouw de context zoals de echte callers: totalen vooraf uit de
        ONGEFILTERDE lijst, meegegeven aan de bouwer (die ze moet herleiden)."""
        lines = list(self.order.lines.select_related("product").all())
        raw_quantity = sum(line.quantity for line in lines)
        raw_amount = sum((line.line_total_incl_vat for line in lines), Decimal("0.00"))
        return build_packing_slip_context(
            order=self.order,
            order_lines=lines,
            pakbon_number="PB-TEST-1",
            pickup_date=date.today(),
            notes="",
            total_quantity=raw_quantity,
            total_amount=raw_amount,
        )

    def test_zero_shipping_line_is_hidden_and_excluded_from_quantity(self) -> None:
        """Verzendkosten 0,00: regel weg, aantal telt de eenheid niet mee."""
        self._add_line(self.bread, quantity=2, amount=Decimal("3.00"))
        self._add_line(self.shipping, quantity=1, amount=Decimal("0.00"))

        ctx = self._build_context()

        products = [line.product for line in ctx["order_lines"]]
        self.assertNotIn(self.shipping, products)
        self.assertIn(self.bread, products)
        # 2 broden, geen fantoom-verzendkosten-eenheid erbij
        self.assertEqual(ctx["total_quantity"], 2)
        self.assertEqual(ctx["total_amount"], Decimal("6.00"))

    def test_positive_shipping_line_staat_los_onderaan(self) -> None:
        """Verzendkosten > 0: niet tussen de producten, wel apart en in het totaal."""
        self._add_line(self.bread, quantity=2, amount=Decimal("3.00"))
        self._add_line(self.shipping, quantity=1, amount=Decimal("4.95"))

        ctx = self._build_context()

        products = [line.product for line in ctx["order_lines"]]
        self.assertNotIn(self.shipping, products)
        self.assertEqual([line.product for line in ctx["shipping_lines"]], [self.shipping])
        # Het aantal telt alleen wat in de doos gaat; het bedrag telt de verzendkosten mee.
        self.assertEqual(ctx["total_quantity"], 2)
        self.assertEqual(ctx["total_amount"], Decimal("10.95"))

    def test_shipping_label(self) -> None:
        """Naam zonder "verzend" krijgt "Verzendkosten (...)", anders de naam zelf."""
        pakket = Product.objects.create(
            tenant=self.tenant,
            name="Pakket",
            sku="SHIP-PAKKET",
            is_shipping_fee=True,
            shipping_kind="pakket",
        )
        self.assertEqual(
            shipping_label(self._add_line(pakket, 1, Decimal("8.95"))), "Verzendkosten (Pakket)"
        )
        self.assertEqual(
            shipping_label(self._add_line(self.shipping, 1, Decimal("4.95"))), "Verzendkosten"
        )

    def test_pdf_toont_verzendkosten_onder_de_producten(self) -> None:
        """De pakbon-PDF (classic, productie) zet de verzendregel na de producten."""
        from pypdf import PdfReader

        from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_reportlab

        self._add_line(self.bread, quantity=2, amount=Decimal("3.00"))
        pakket = Product.objects.create(
            tenant=self.tenant,
            name="Pakket",
            sku="SHIP-PAKKET",
            is_shipping_fee=True,
            shipping_kind="pakket",
        )
        self._add_line(pakket, quantity=1, amount=Decimal("8.95"))
        ctx = self._build_context()
        ctx["packbon_show_prices"] = True

        pdf = generate_packing_slip_pdf_reportlab(ctx, paper_size="A5")

        tekst = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn("Verzendkosten (Pakket)", tekst)
        self.assertLess(tekst.index("Volkoren desembrood"), tekst.index("Verzendkosten (Pakket)"))
        totaal = tekst.rindex("Totaal")  # de eerste "Totaal" is de kolomkop
        self.assertLess(tekst.index("Verzendkosten (Pakket)"), totaal)

    def test_free_regular_product_is_not_filtered(self) -> None:
        """Guard: een gratis regulier product (geen is_shipping_fee) blijft staan."""
        freebie = Product.objects.create(
            tenant=self.tenant, name="Gratis proevertje", sku="FREE-001", is_active=True
        )
        self._add_line(self.bread, quantity=2, amount=Decimal("3.00"))
        self._add_line(freebie, quantity=1, amount=Decimal("0.00"))

        ctx = self._build_context()

        products = [line.product for line in ctx["order_lines"]]
        self.assertIn(freebie, products)
        self.assertEqual(ctx["total_quantity"], 3)

    def test_total_amount_matches_remaining_lines(self) -> None:
        """Consistentie: total_amount == som van wat de renderer per regel toont."""
        self._add_line(self.bread, quantity=2, amount=Decimal("3.00"))
        self._add_line(self.shipping, quantity=1, amount=Decimal("0.00"))

        ctx = self._build_context()

        expected = sum(
            (line.display_total_incl_vat for line in ctx["order_lines"]), Decimal("0.00")
        )
        self.assertEqual(ctx["total_amount"], expected)

    def test_total_amount_volgt_getoonde_regels_bij_split_afronding(self) -> None:
        """Pakbon klopt met zichzelf bij een split-deelregel (daan-bloesemkamp-geval).

        Een deelorder uit een split houdt de stukprijs-incl-snapshot van de
        parent (``unit_price_incl``), terwijl ``total_price + total_tax`` door de
        per-tarief BTW-afronding een cent afwijkt. De renderer drukt per regel
        ``display_total_incl_vat`` (= ``stukprijs incl × aantal``) af; het
        eindtotaal moet daar exact op uitkomen, niet op ``line_total_incl_vat``.
        """
        # 1x Zondagsbrood: klant zag EUR 5,00 incl; split-afronding gaf 4,59 + 0,42 = 5,01.
        OrderLine.objects.create(
            order=self.order,
            product=self.bread,
            quantity=1,
            unit_price=Decimal("4.59"),
            unit_price_incl=Decimal("5.00"),
            total_price=Decimal("4.59"),
            total_tax=Decimal("0.42"),
        )

        ctx = self._build_context()

        line = ctx["order_lines"][0]
        # De twee formules lopen hier bewust 1 cent uiteen.
        self.assertEqual(line.display_total_incl_vat, Decimal("5.00"))
        self.assertEqual(line.line_total_incl_vat, Decimal("5.01"))
        # Het pakbon-eindtotaal volgt de getoonde regel (5,00), niet de 5,01.
        self.assertEqual(ctx["total_amount"], Decimal("5.00"))

    def test_helper_drops_only_zero_shipping_lines(self) -> None:
        """De pure helper laat alleen 0-verzendkosten weg, muteert de input niet."""
        self._add_line(self.bread, quantity=2, amount=Decimal("3.00"))
        self._add_line(self.shipping, quantity=1, amount=Decimal("0.00"))
        lines = list(self.order.lines.select_related("product").all())

        result = drop_zero_shipping_lines(lines)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].product, self.bread)
        # input-lijst ongewijzigd (pure functie)
        self.assertEqual(len(lines), 2)
