"""Laadlijst: de pakbon van een interne bestelling, zonder prijzen, met het punt als ontvanger."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest import mock

from django.http import HttpResponse
from django.urls import reverse
from pypdf import PdfReader

from orders.models import Order, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.packing_slip_reportlab_v2 import generate_packing_slip_pdf_flow
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis


def _context(order: Order) -> dict[str, Any]:
    regels = list(order.lines.all())
    return build_packing_slip_context(
        order=order,
        order_lines=regels,
        pakbon_number="1",
        pickup_date=order.fulfilment_date,
        notes="",
        total_quantity=0,
        total_amount=Decimal("0"),
    )


def _tekst(pdf: bytes) -> str:
    """Pdf-tekst; de titel staat gespatieerd in kapitalen ("L A A D L I J S T")."""
    tekst = "\n".join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)
    return tekst.replace("L A A D L I J S T", "Laadlijst").replace("P A K B O N", "Pakbon")


class LaadlijstContextTests(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.punt.address = "Marktplein 1\n1234 AB Teststad"
        self.punt.save(update_fields=["address"])
        self.order = self._maak(ZATERDAG, 4).order

    def test_titel_laadlijst_zonder_prijzen(self) -> None:
        ctx = _context(self.order)
        self.assertEqual(ctx["document_title"], "Laadlijst")
        self.assertFalse(ctx["packbon_show_prices"])
        self.assertFalse(ctx["toon_adresblok"])

    def test_ontvanger_is_het_punt_zonder_klantgegevens(self) -> None:
        ctx = _context(self.order)
        self.assertEqual(ctx["recipient_person"], "Markt Teststad")
        self.assertEqual(
            (ctx["recipient_company"], ctx["recipient_email"], ctx["recipient_phone"]), ("", "", "")
        )
        self.assertEqual(ctx["recipient_address_lines"], ["Marktplein 1", "1234 AB Teststad"])
        self.assertEqual(ctx["recipient_address_label"], "Verkooppunt")
        self.assertEqual(ctx["company_name"], "")
        # Het punt staat al als ontvanger: geen tweede blok "Afhaalpunt".
        self.assertIsNone(ctx["pickup_location"])

    def test_punt_zonder_adres_toont_de_naam_rechts(self) -> None:
        self.punt.address = ""
        self.punt.save(update_fields=["address"])
        self.assertEqual(_context(self.order)["recipient_address_lines"], ["Markt Teststad"])

    def test_pdf_zegt_laadlijst_en_het_punt_zonder_bedragen(self) -> None:
        tekst = _tekst(generate_packing_slip_pdf_flow(_context(self.order)))
        self.assertIn("Laadlijst", tekst)
        self.assertNotIn("Pakbon", tekst)
        self.assertIn("Laadlijst nr:", tekst)
        self.assertEqual(tekst.count("Markt Teststad"), 1)  # alleen onder de titel
        self.assertNotIn("Verkooppunt", tekst)
        self.assertIn(self.brood.name, tekst)
        self.assertNotIn("€", tekst)

    def test_klantbestelling_blijft_een_pakbon(self) -> None:
        order = self._bestel(ZATERDAG, 2)
        ctx = _context(order)
        self.assertNotIn("document_title", ctx)
        self.assertIn("Pakbon", _tekst(generate_packing_slip_pdf_flow(ctx)))


class LaadlijstDagTests(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.url = reverse("orders:laadlijst_dag")

    def _get(self, **params: str):  # type: ignore[no-untyped-def]
        return self.client.get(self.url, params, HTTP_HOST=self.host)

    def test_alle_interne_bestellingen_van_het_punt_op_die_dag(self) -> None:
        self._maak(ZATERDAG, 4)
        self._maak(ZATERDAG, 2)
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Teststad", is_eigen_verkooppunt=True
        )
        self._maak(ZATERDAG, 9, punt=winkel)
        self._bestel(ZATERDAG, 3)

        with mock.patch("orders.views.pdf_views.generate_batch_packing_slip_pdf") as genereer:
            genereer.return_value = HttpResponse(b"", content_type="application/pdf")
            self._get(datum=ZATERDAG.isoformat(), punt="Markt Teststad")

        slips = genereer.call_args.args[0]
        self.assertEqual(len(slips), 2)
        self.assertTrue(all(s["document_title"] == "Laadlijst" for s in slips))
        self.assertTrue(all(s["order"].pickup_location_id == self.punt.pk for s in slips))

    def test_geeft_een_pdf(self) -> None:
        self._maak(ZATERDAG, 4)
        antwoord = self._get(datum=ZATERDAG.isoformat(), punt="Markt Teststad")
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord["Content-Type"], "application/pdf")
        self.assertIn("Laadlijst", _tekst(antwoord.content))

    def test_niets_voor_dat_punt_404(self) -> None:
        self.assertEqual(
            self._get(datum=ZATERDAG.isoformat(), punt="Markt Teststad").status_code, 404
        )

    def test_foute_datum_404(self) -> None:
        self.assertEqual(self._get(datum="morgen", punt="Markt Teststad").status_code, 404)

    def test_punt_van_een_andere_tenant_lekt_niet(self) -> None:
        ander = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Markt Teststad", is_eigen_verkooppunt=True
        )
        self.assertNotEqual(ander.pk, self.punt.pk)
        self._bestel(ZATERDAG, 3)  # klantorder telt niet mee
        self.assertEqual(
            self._get(datum=ZATERDAG.isoformat(), punt="Markt Teststad").status_code, 404
        )


class LaadlijstScopeTests(_InternBasis):
    def test_laadlijst_van_order_van_andere_tenant_404(self) -> None:
        order = self._maak(ZATERDAG, 4).order
        url = reverse("orders:packing_slip", args=[order.pk]) + "?format=pdf"
        host = f"backoffice.{self.OTHER_DOMAIN}"
        self.assertEqual(self.other_client.get(url, HTTP_HOST=host).status_code, 404)
