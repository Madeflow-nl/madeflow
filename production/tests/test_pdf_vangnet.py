"""Vangnet: het werkvel, de pakbon en de factuur blijven gelijk.

Het printblad van de productielijst deelt kleuren, letters en bouwstenen met deze
drie documenten (`orders/pdf/shared.py`, `orders/pdf/fonts.py`). Een rode test hier
betekent: je hebt een gedeeld bestand geraakt en daarmee een document veranderd dat
niet mocht veranderen. Draai de wijziging terug.

Bewust verversen mag alleen bij een bedoelde wijziging aan dat ene document of bij
een nieuwe versie van reportlab: lees de nieuwe sha256 uit de foutmelding, bekijk de
pdf zelf, en zet de waarde hieronder in dezelfde commit als de wijziging.

Wat er vastligt is de sha256 over het paginaformaat en de uitgepakte tekeninstructies
van elk blad: elke lijn, kleur, maat, positie en letter. Het hele bestand is op één
machine ook byte-gelijk te krijgen (gemeten met `reportlab.rl_config.invariant` aan),
maar bevat de aanmaakdatum, het document-id en met zlib ingepakte stromen; die
laatste hangen af van de zlib op de machine. De tekeninstructies niet, en daarmee
hoeft `invariant` niet aan en blijft de app-configuratie ongemoeid.

De factuurservice neemt datum en jaartal van de echte klok (`date.today()`); de test
zet die waarden daarom zelf vast.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.dispatcher import generate_packing_slip_pdf
from orders.services.invoice_pdf_render import render_invoice_pdf
from orders.services.invoice_service import create_invoice_for_order
from production.dataclasses import (
    DagkaartContext,
    DagkaartIngredient,
    DagkaartIngredientGroup,
    DagkaartSummary,
    FamilyProduct,
    FamilySection,
    FamilySectionIngredient,
    ProductFamily,
)
from production.pdfs.bereiding_v2_werkvel import generate_werkvel_pdf
from products.models import Product

VERWACHT = {
    "werkvel": "0639d66f31856635852791ecea39f72c1f31af35c65fb0fcbba28584a71d6039",
    "pakbon": "97880463ea6a32f9e9b2ef1a7723ae088d1f1d58c7a35fe4fc7efb42208d2f4f",
    "factuur": "a7ea6cd9032e6a7f463a5006d05483d91d06c6e15bab05d574e2d2622abd0029",
}
# Vaste sleutels, zodat een volgnummer uit de database nooit in de pdf belandt.
ORDER_ID = 910_001


def _familie(naam: str, aantal: int) -> ProductFamily:
    producten = [
        FamilyProduct(
            product_id=n + 1,
            product_name=f"{naam} {n + 1}",
            short_name=f"{naam[:6]}{n + 1}",
            quantity=6,
            weight_g=500,
            dough_weight_g=3000,
            portion_weight_g=None,
            batch_count=None,
        )
        for n in range(aantal)
    ]
    sectie = FamilySection(
        label=naam,
        role="hoofddeeg",
        prep_notes="",
        child_refs=[],
        ingredients=[
            FamilySectionIngredient(
                name="Tarwebloem",
                weights_per_product=[Decimal("1000")] * aantal,
                total=Decimal("1000") * aantal,
            )
        ],
        subtotal_per_product=[Decimal("1000")] * aantal,
    )
    return ProductFamily(label=naam, basis_recipe_name=naam, products=producten, sections=[sectie])


def _afdruk(pdf: bytes) -> str:
    """sha256 over het formaat en de uitgepakte tekeninstructies van elk blad."""
    digest = hashlib.sha256()
    for page in PdfReader(BytesIO(pdf)).pages:
        box = page.mediabox
        digest.update(f"{float(box.width):.1f}x{float(box.height):.1f}".encode())
        contents = page.get_contents()
        assert contents is not None
        digest.update(contents.get_data())
    return digest.hexdigest()


class PdfVangnetTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        for veld, waarde in (
            ("name", "Bakkerij Vangnet"),
            ("company_address", "Ovenstraat 1"),
            ("company_postcode", "1234 AB"),
            ("company_city", "Voorbeelddorp"),
            ("kvk_number", "12345678"),
            ("btw_number", "NL001234567B01"),
            ("iban", "NL00 INGB 0001 2345 67"),
            ("invoice_prefix", "F"),
        ):
            setattr(self.tenant, veld, waarde)
        self.tenant.save()

    def _order(self) -> Order:
        locatie = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        product = Product.objects.create(
            name="Vangnetbrood", tenant=self.tenant, vat_category=self.vat_laag
        )
        order = Order.objects.create(
            id=ORDER_ID,
            order_number="VN-2026-0001",
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=self._fixed_now_minus(1),
            pickup_date=date(2026, 5, 7),
            pickup_location=locatie,
            total=Decimal("10.00"),
            billing_name="Vera Vangnet",
            billing_address_1="Deegweg 2",
            billing_postcode="4321 BA",
            billing_city="Voorbeelddorp",
            payment_method="on_account",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.09"),
        )
        return order

    def _toets(self, naam: str, pdf: bytes) -> None:
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertEqual(
            _afdruk(pdf),
            VERWACHT[naam],
            f"De pdf van {naam} is veranderd: je hebt een gedeeld bestand geraakt.",
        )

    def test_werkvel_blijft_gelijk(self) -> None:
        families = [_familie("Zondagsbrood", 3), _familie("Boterkoek", 1)]
        dagkaart = DagkaartContext(
            date_from=date(2026, 5, 6),
            date_to=date(2026, 5, 7),
            bakery_name="Bakkerij Vangnet",
            summary=DagkaartSummary(
                product_count=4,
                total_pieces=24,
                total_dough_kg=Decimal("12"),
                preparation_count=2,
            ),
            products=[],
            ingredient_groups=[
                DagkaartIngredientGroup(
                    category="bloem",
                    ingredients=[
                        DagkaartIngredient(name="Tarwebloem", total_g=Decimal("4000"), breakdown=[])
                    ],
                )
            ],
            process_clusters=[],
        )

        self._toets("werkvel", generate_werkvel_pdf(dagkaart, families, self.tenant).pdf)

    def test_pakbon_blijft_gelijk(self) -> None:
        order = self._order()
        regels = list(order.lines.all())
        context = build_packing_slip_context(
            order=order,
            order_lines=regels,
            pakbon_number="1001",
            pickup_date=order.pickup_date,
            notes="Graag gesneden.",
            total_quantity=2,
            total_amount=Decimal("10.00"),
        )

        self._toets("pakbon", generate_packing_slip_pdf(context))

    def test_factuur_blijft_gelijk(self) -> None:
        factuur = create_invoice_for_order(self._order(), tenant=self.tenant)
        # Datum en jaartal komen in de service van de echte klok; hier vastgezet.
        factuur.invoice_number = "F-2026-0001"
        factuur.invoice_date = date(2026, 5, 6)
        factuur.due_date = date(2026, 5, 20)
        factuur.save(update_fields=["invoice_number", "invoice_date", "due_date"])

        self._toets("factuur", render_invoice_pdf(factuur))
