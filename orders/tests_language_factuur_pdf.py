"""Factuur-PDF in de documenttaal: kop, datum en bedragen (D01, 65T001+)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

from django.utils import timezone, translation
from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order, OrderLine
from orders.pdf.dispatcher import Layout, generate_invoice_pdf
from orders.services.invoice_pdf_render import render_invoice_pdf
from orders.services.invoice_service import create_invoice_for_order
from products.models import Product

LAYOUTS: tuple[Layout, ...] = ("classic", "flow")


class FactuurPdfTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )

    def invoice(self, language: str) -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("1234.50"),
            billing_name=self.customer.name,
            billing_email="klant@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            language=language,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("617.25"),
            total_price=Decimal("1234.50"),
            total_tax=Decimal("101.93"),
            tax_rate=Decimal("0.0900"),
        )
        invoice = create_invoice_for_order(order, self.tenant)
        Invoice.objects.filter(pk=invoice.pk).update(
            invoice_date=date(2026, 3, 15), due_date=date(2026, 3, 29)
        )
        invoice.refresh_from_db()
        return invoice

    def tekst(self, pdf: bytes) -> str:
        return " ".join(" ".join(p.extract_text().split()) for p in PdfReader(BytesIO(pdf)).pages)

    def render(self, invoice: Invoice, layout: Layout, **extra: Any) -> str:
        with translation.override(invoice.language):
            context = {**build_invoice_context(invoice), **extra}
            return self.tekst(generate_invoice_pdf(context, layout=layout))

    def test_nl_kop_datum_en_bedrag_blijven_gelijk(self) -> None:
        invoice = self.invoice("nl")
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                tekst = self.render(invoice, layout)
                for stuk in (
                    "F A C T U U R",
                    "Factuur nr:",
                    "Factuurdatum: 15/03/2026",
                    "Vervaldatum: 29/03/2026",
                    "FACTUURADRES",
                    "€ 1234,50",
                    "29 maart 2026",
                ):
                    self.assertIn(stuk, tekst)

    def test_kop_datum_en_bedrag_volgen_de_documenttaal(self) -> None:
        verwacht = {
            "en": ("I N V O I C E", "Invoice date: 15/03/2026", "Due date:", "€1,234.50"),
            "de": (
                "R E C H N U N G",
                "Rechnungsdatum: 15.03.2026",
                "Fälligkeitsdatum:",
                "1.234,50 €",
                "29. März 2026",
            ),
            "fr": ("F A C T U R E", "Date de facture : 15/03/2026", "Commande :", "1 234,50 €"),
        }
        for language, stukken in verwacht.items():
            invoice = self.invoice(language)
            for layout in LAYOUTS:
                with self.subTest(language=language, layout=layout):
                    tekst = self.render(invoice, layout)
                    for stuk in stukken:
                        self.assertIn(stuk, tekst)
                    self.assertNotIn("Factuurdatum", tekst)
        self.assertIn("1.234,50 €", self.tekst(render_invoice_pdf(self.invoice("de"))))

    def test_creditfactuur_kop_in_de_documenttaal(self) -> None:
        extra = {
            "is_credit_note": True,
            "credit_for_number": "F2026-0001",
            "credit_for_date": date(2026, 3, 1),
            "correction_reason": "Twee broden te veel",
        }
        de = self.render(self.invoice("de"), "flow", **extra)
        self.assertIn("G U T S C H R I F T", de)
        self.assertIn("Korrektur zu: F2026-0001 vom 01.03.2026", de)
        self.assertIn("Grund: Twee broden te veel", de)
        nl = self.render(self.invoice("nl"), "classic", **extra)
        self.assertIn("Correctie op: F2026-0001 d.d. 01/03/2026", nl)
        self.assertIn("C R E D I T F A C T U U R", nl)

    def test_tabel_en_prijsopbouw_in_de_documenttaal(self) -> None:
        invoice = self.invoice("de")
        context = build_invoice_context(invoice)
        groep = {
            "order_number": "BLU-1",
            "order_date": "2026-03-10",
            "order_total": "1234.50",
            "items": context["invoice_lines"],
            "item_count": 1,
        }
        varianten = {
            "plat": {},
            "groep": {"is_multi_order": True, "order_groups": [groep, groep]},
            "compact": {"is_multi_order": True, "is_compact_mode": True, "order_groups": [groep]},
        }
        verwacht = {
            "plat": ("P R O D U K T", "Anzahl", "Preis", "MwSt. 9%", "Gesamtbetrag inkl. MwSt."),
            "groep": ("Bestellung #BLU-1", "Zwischensumme", "P R E I S A U F S T E L L U N G"),
            "compact": ("Bestellung", "1 Produkt", "Datum"),
        }
        for naam, extra in varianten.items():
            for layout in LAYOUTS:
                with self.subTest(variant=naam, layout=layout):
                    tekst = self.render(invoice, layout, **extra)
                    for stuk in verwacht[naam]:
                        self.assertIn(stuk, tekst)
                    self.assertNotIn("Totaal incl. BTW", tekst)
        meer: dict[str, Any] = {"is_multi_order": True, "is_compact_mode": True}
        meer["order_groups"] = [{**groep, "item_count": 3}]
        self.assertIn("3 Produkte", self.render(invoice, "flow", **meer))
        nl = self.render(self.invoice("nl"), "classic", **meer)
        self.assertIn("3 producten", nl)
        self.assertIn("P R I J S O P B O U W", nl)

    def test_betaalsectie_en_terugbetaling_in_de_documenttaal(self) -> None:
        urls = {"pay_ideal_url": "https://x.test/i", "pay_bitcoin_url": "https://x.test/b"}
        verwacht = {
            "nl": ("B E T A L E N", "Graag voldoen vóór 29 maart 2026", "T.n.v.", "Kenmerk"),
            "en": ("P A Y M E N T", "Please pay by 29 March 2026", "Payee", "Scan with your"),
            "fr": ("Merci de régler avant le 29 mars 2026", "Titulaire", "Montant à payer"),
        }
        for language, stukken in verwacht.items():
            invoice = self.invoice(language)
            for layout in LAYOUTS:
                with self.subTest(language=language, layout=layout):
                    tekst = self.render(invoice, layout, **urls)
                    for stuk in stukken:
                        self.assertIn(stuk, tekst)
        credit = {"is_credit_note": True, "credit_for_number": "F1"}
        de = self.render(self.invoice("de"), "classic", **credit)
        self.assertIn("RÜCKERSTATTUNG", de)
        self.assertIn("Diesen Betrag erstatten wir auf dein Konto zurück.", de)
        nl = self.render(self.invoice("nl"), "flow", **credit)
        self.assertIn("TERUGBETALING Dit bedrag storten wij terug op je rekening.", nl)

    def test_footer_bedrijfsblok_contact_en_betaalblok_in_de_documenttaal(self) -> None:
        self.tenant.company_phone = "038 1234567"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save()
        betaald = {
            "payment_is_paid": True,
            "payment_method_display": "Ideal <b>",
            "payment_status_display": "x",
            "mollie_payment_id": "tr_abc",
            "paid_at": date(2026, 3, 9),
        }
        verwacht = {
            "nl": ("KvK: 12345678", "BTW: NL123456789B01", "Tel: 038", "Email: bakker@", "CONTACT"),
            "en": ("Chamber of Commerce: 12345678", "VAT: NL123", "Email: bakker@", "Reference:"),
            "de": ("Handelsregister: 12345678", "USt-IdNr.: NL123", "Tel.: 038", "KONTAKT"),
            "fr": ("Registre du commerce : 12345678", "Tél. : 038", "Payé le : 09/03/2026"),
        }
        for language, stukken in verwacht.items():
            invoice = self.invoice(language)
            for layout in LAYOUTS:
                with self.subTest(language=language, layout=layout):
                    tekst = self.render(invoice, layout, **betaald)
                    for stuk in stukken:
                        self.assertIn(stuk, tekst)
                    # Een betaalwaarde met opmaak wordt tekst, geen markup.
                    self.assertIn("Ideal <b>", tekst)
        leeg = self.render(self.invoice("de"), "classic", recipient_address_lines=[])
        self.assertIn("Entfällt", leeg)
        self.assertIn("Zahlungsart: ", leeg)

    def test_betaalstatus_en_betaalwijze_in_de_documenttaal(self) -> None:
        from orders.invoice_context import _build_payment_context

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("5.00"),
            payment_method="cod",
        )
        verwacht = {"nl": ("Contant/pin", "Te voldoen"), "fr": ("Espèces/carte", "À régler")}
        for language, labels in verwacht.items():
            with translation.override(language):
                context = _build_payment_context([order])
            self.assertEqual(
                (context["payment_method_display"], context["payment_status_display"]), labels
            )
            self.assertIs(context["payment_is_paid"], False)
        order.payment_method = "iets_anders"
        with translation.override("de"):
            self.assertEqual(_build_payment_context([order])["payment_status_display"], "Unbekannt")
        pdf = self.render(self.invoice("de"), "classic")
        self.assertIn("Zahlungsart: Auf Rechnung Status: Offen", pdf)
