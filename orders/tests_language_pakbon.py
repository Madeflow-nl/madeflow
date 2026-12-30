"""Pakbon in de taal van de bestelling (D04, 65T007/65T008; besluit productowner 2026-11-17).

Kop, metaregels, tabelkoppen, totaalregel, adresblok, betaal- en verzendregel volgen `Order.language`; een NL-order
blijft woordelijk gelijk en de taal van het request (medewerker) lekt niet in de pakbon.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.utils import timezone, translation
from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_classic
from products.models import Product

VERWACHT = {
    "nl": (
        "P A K B O N",
        "P R O D U C T",
        "Aantal",
        "Check",
        "Prijs",
        "Totaal incl. BTW",
        "Leverdatum: 10/03/2026",
        "Pakbon nr: PB-1",
        "AFLEVERADRES",
        "CONTACT",
        "OPMERKINGEN",
        "Tekst: Gefeliciteerd",
        "Verzendkosten (Pakket)",
        "Betaalwijze: Te voldoen bij afhalen",
    ),
    "en": (
        "P A C K I N G S L I P",
        "Price",
        "Total incl. VAT",
        "Delivery date: 10/03/2026",
        "Packing slip no.: PB-1",
        "DELIVERY ADDRESS",
        "COMMENTS",
        "Text: Gefeliciteerd",
        "Shipping (Pakket)",
        "Payment method: To pay on collection",
    ),
    "de": (
        "Lieferdatum: 10/03/2026",
        "LIEFERADRESSE",
        "L I E F E R S C H E I N",
        "P R O D U K T",
        "Summe inkl. MwSt.",
    ),
    "fr": (
        "Date de livraison : 10/03/2026",
        "ADRESSE DE LIVRAISON",
        "dont TVA",
        "Mode de paiement : À régler au retrait",
    ),
}


class PakbonTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.product = Product.objects.create(tenant=self.tenant, name="Desembrood")
        self.pakket = Product.objects.create(
            tenant=self.tenant, name="Pakket", is_shipping_fee=True, shipping_kind="pakket"
        )

    def pakbon(self, taal: str) -> str:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("7.00"),
            shipping_address_1="Teststraat 1",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
            notes="Graag aanbellen",
            payment_method="cod",
            language=taal,
        )
        verzend = OrderLine.objects.create(
            order=order, product=self.pakket, quantity=1, unit_price=Decimal("4.95")
        )
        regel = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.58"),
            custom_text="Gefeliciteerd",
        )
        # De medewerker werkt in het Duits: dat mag de pakbon niet raken.
        with translation.override("de" if taal != "de" else "en"):
            context = build_packing_slip_context(
                order=order,
                order_lines=[regel, verzend],
                pakbon_number="PB-1",
                pickup_date=date(2026, 3, 10),
                notes=order.notes,
                total_quantity=2,
                total_amount=Decimal("7.00"),
            )
            pdf = generate_packing_slip_pdf_classic(context)
        self.assertEqual(context["document_language"], taal)
        tekst = " ".join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)
        return " ".join(tekst.replace("\xa0", " ").split())

    def test_pakbon_in_de_ordertaal(self) -> None:
        for taal, zinnen in VERWACHT.items():
            tekst = self.pakbon(taal)
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, tekst)

    def test_nl_order_houdt_nl_pakbon(self) -> None:
        tekst = self.pakbon("nl")
        for vreemd in ("Lieferdatum", "Delivery", "Price", "MwSt"):
            with self.subTest(vreemd=vreemd):
                self.assertNotIn(vreemd, tekst)
