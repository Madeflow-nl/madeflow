"""Factuurmail (HTML) en onderwerp in de taal van de factuur (76T008); NL woordelijk gelijk."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.communication_models import CommunicationContext
from notifications.email_queue.render_language import presentatietaal
from orders.models import Invoice, Order, OrderLine
from orders.services import invoice_email as factuurmail
from orders.services.invoice_service import create_invoice_for_order
from products.models import Product

VERWACHT = {
    "nl": "Factuur {nr} - {bakkerij}|Factuur {nr} - EUR 10,83|Beste {naam},|Bijgaand vind je "
    "factuur {nr} ter hoogte van EUR 10,83.|Betaalgegevens|Factuurnummer|Bedrag|Vervaldatum|Referentie",
    "en": "Invoice {nr} - {bakkerij}|Invoice {nr} - EUR 10.83|Dear {naam},|Please find attached "
    "invoice {nr} for EUR 10.83.|Payment details|Invoice number|Amount|Due date|Reference",
    "de": "Rechnung {nr} - {bakkerij}|Rechnung {nr} - EUR 10,83|Hallo {naam},|Anbei findest du "
    "die Rechnung {nr} über EUR 10,83.|Zahlungsdaten|Rechnungsnummer|Betrag|Verwendungszweck",
    "fr": "Facture {nr} - {bakkerij}|Facture {nr} - EUR 10,83|Bonjour {naam},|Vous trouverez "
    "ci-joint la facture {nr} d’un montant de EUR 10,83.|Coordonnées de paiement|Numéro de "
    "facture|Montant|Référence",
}
KNOP = {
    "nl": "Beste klant,|Betaal direct|Of maak het bedrag over:|reeds voldaan",
    "en": "Dear customer,|Pay now|Or transfer the amount:|already been paid",
    "de": "Hallo,|Jetzt bezahlen|Oder überweise den Betrag:|bereits bezahlt",
    "fr": "Bonjour,|Payer maintenant|Ou virez le montant :|déjà été réglée",
}


class FactuurmailTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("10.00"),
            billing_name=self.customer.name,
            billing_email="klant@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        self.invoice = create_invoice_for_order(order, self.tenant)

    def _vul(self, tekst: str) -> str:
        snapshot = self.invoice.recipient_snapshot or {}
        naam = snapshot.get("company") or snapshot.get("person")
        return tekst.format(nr=self.invoice.invoice_number, bakkerij=self.tenant.name, naam=naam)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_directe_factuurmail_in_de_documenttaal(self) -> None:
        for taal, regel in VERWACHT.items():
            onderwerp, *zinnen = regel.split("|")
            with self.subTest(taal=taal):
                # Elke taal een eigen event: de vaste context is idempotent per factuur.
                CommunicationContext.objects.all().delete()
                Invoice.objects.filter(pk=self.invoice.pk).update(language=taal, sent_at=None)
                self.invoice.refresh_from_db()
                mail.outbox.clear()
                with (
                    patch("orders.services.invoice_email._ensure_pdf"),
                    patch.object(factuurmail, "create_invoice_payment_link", return_value=None),
                    patch("orders.services.invoice_email._finalize_sent_invoice"),
                    translation.override("de" if taal != "de" else "en"),
                ):
                    self.assertTrue(factuurmail.send_invoice_email(self.invoice))
                bericht = mail.outbox[-1]
                assert isinstance(bericht, EmailMultiAlternatives)
                self.assertEqual(bericht.subject, self._vul(onderwerp))
                html = str(bericht.alternatives[0][0])
                for zin in zinnen:
                    self.assertIn(self._vul(zin), html)
                self.assertIn("NL91ABNA0417164300", html)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_metadata_past_binnen_de_grens_van_de_mailprovider(self) -> None:
        """Postmark weigert een mail zodra een veldnaam langer is dan 20 tekens.

        Sinds de taalcontext meeging stond hier de interne sleutel van 24 tekens:
        elke directe factuurmail werd geweigerd, de factuur bleef onverstuurd en
        kwam daardoor ook niet in de boekhouding.
        """
        from notifications.provider_metadata import CONTEXT_REF_FIELD, MAX_FIELD_NAME_LENGTH

        with (
            patch("orders.services.invoice_email._ensure_pdf"),
            patch.object(factuurmail, "create_invoice_payment_link", return_value=None),
            patch("orders.services.invoice_email._finalize_sent_invoice"),
        ):
            self.assertTrue(factuurmail.send_invoice_email(self.invoice))
        metadata: dict[str, str] = getattr(mail.outbox[-1], "metadata")  # noqa: B009
        context = CommunicationContext.objects.get()
        self.assertEqual(metadata[CONTEXT_REF_FIELD], str(context.pk))
        self.assertLessEqual(max(map(len, metadata)), MAX_FIELD_NAME_LENGTH)

    def test_knop_betaald_en_zonder_naam(self) -> None:
        for taal, regel in KNOP.items():
            aanhef, knop, overmaken, betaald = regel.split("|")
            with self.subTest(taal=taal), presentatietaal(taal):
                ctx = factuurmail._build_invoice_email_context(
                    self.invoice, "https://pay.example/x"
                )
                ctx["klant_zonder_naam"] = True
                html = render_to_string("emails/invoice_email.html", ctx)
                for zin in (aanhef, knop, overmaken):
                    self.assertIn(zin, html)
                ctx["is_paid"] = True
                self.assertIn(betaald, render_to_string("emails/invoice_email.html", ctx))

    def test_datums_in_de_notatie_van_de_mailtaal(self) -> None:
        """DE met punt: "8. Oktober 2026" (76T018); NL, EN en FR ongewijzigd."""
        Invoice.objects.filter(pk=self.invoice.pk).update(
            invoice_date=date(2026, 10, 8), due_date=date(2026, 10, 22)
        )
        self.invoice.refresh_from_db()
        verwacht = {
            "nl": "8 oktober 2026|22 oktober 2026",
            "en": "8 October 2026|22 October 2026",
            "de": "8. Oktober 2026|22. Oktober 2026",
            "fr": "8 octobre 2026|22 octobre 2026",
        }
        for taal, regel in verwacht.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                ctx = factuurmail._build_invoice_email_context(self.invoice)
                self.assertEqual(f"{ctx['invoice_date']}|{ctx['due_date']}", regel)

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            ctx = factuurmail._build_invoice_email_context(self.invoice)
            html = render_to_string("emails/invoice_email.html", ctx)
            onderwerp = factuurmail.factuur_onderwerp(self.invoice)  # volgt de actieve taal
        self.assertEqual(onderwerp, self._vul(VERWACHT["fr"].split("|")[0]))
        for zin in VERWACHT["nl"].split("|")[2:]:
            self.assertIn(self._vul(zin), html)

    def test_bedrag_in_de_getalnotatie_van_de_mailtaal(self) -> None:
        """76T024 (besluit productowner 2026-11-18, 2a): elk bedrag per mailtaal, NL met komma."""
        Invoice.objects.filter(pk=self.invoice.pk).update(total_incl_vat=Decimal("1234.50"))
        self.invoice.refresh_from_db()
        verwacht = {
            "nl": ("EUR 1234,50", "ter hoogte van EUR 1234,50."),
            "en": ("EUR 1,234.50", "for EUR 1,234.50."),
            "de": ("EUR 1.234,50", "über EUR 1.234,50."),
            "fr": ("EUR 1 234,50", "d’un montant de EUR 1 234,50."),
        }
        for taal, (bedrag, zin) in verwacht.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                ctx = factuurmail._build_invoice_email_context(self.invoice, "")
                ctx["bank_iban"] = "NL91ABNA0417164300"
                html = render_to_string("emails/invoice_email.html", ctx)
                tekst = render_to_string("emails/invoice_email.txt", ctx)
                self.assertIn(f"{bedrag}</td>", html)  # regel "Bedrag"
                self.assertIn(f"- {bedrag}", html)  # preheader
                self.assertIn(zin, html)
                self.assertIn(zin, tekst)
                self.assertIn(f": {bedrag}", tekst)
                self.assertNotIn("1234.50", html + tekst)
