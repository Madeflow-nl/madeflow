"""Creditmail (HTML) en onderwerp in de taal van de creditfactuur (76T010); NL woordelijk gelijk."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import translation

from core.test_base import MadeFlowTestCase
from notifications.communication_models import CommunicationContext
from notifications.email_queue.render_language import presentatietaal
from orders.models import Invoice
from orders.services import invoice_email as factuurmail

VERWACHT = {
    "nl": "Creditfactuur {cn} - {bakkerij}|Creditfactuur {cn} - correctie op {nr}|Beste {naam},|"
    "Wij hebben een correctie doorgevoerd op factuur {nr}. Hierbij ontvang je creditfactuur {cn} "
    "van &euro; 5,42.|Gecrediteerde regels|Te crediteren|Wij maken &euro; 5,42 binnenkort naar je "
    "over.|Factuur {nr} betaal je gewoon volledig.|De creditfactuur zit als PDF bij deze mail.",
    "en": "Credit note {cn} - {bakkerij}|Credit note {cn} - correction to invoice {nr}|Dear {naam},|"
    "We have made a correction to invoice {nr}. Here is your credit note {cn} for €5.42.|Credited "
    "lines|Amount credited|We will transfer €5.42 to you shortly.|Please pay invoice {nr} in full "
    "as usual.|The credit note is attached to this email as a PDF.",
    "de": "Gutschrift {cn} - {bakkerij}|Gutschrift {cn} - Korrektur zur Rechnung {nr}|Hallo {naam},|"
    "Wir haben die Rechnung {nr} korrigiert. Hier ist deine Gutschrift {cn} über 5,42\u00a0€.|"
    "Gutgeschriebene Positionen|Gutschriftbetrag|Wir überweisen dir 5,42\u00a0€ in Kürze.|Die "
    "Rechnung {nr} bezahlst du wie gewohnt vollständig.|Die Gutschrift hängt als PDF an dieser Mail.",
    "fr": "Avoir {cn} - {bakkerij}|Avoir {cn} - correction de la facture {nr}|Bonjour {naam},|Nous "
    "avons apporté une correction à la facture {nr}. Voici votre avoir {cn} d’un montant de "
    "5,42\u00a0€.|Lignes créditées|Montant crédité|Nous vous virerons 5,42\u00a0€ prochainement.|"
    "Veuillez régler la facture {nr} intégralement, comme prévu.|L’avoir est joint à cet e-mail "
    "au format PDF.",
}
MOLLIE = {
    "nl": "Beste klant,|Wij storten &euro; 5,00 terug op de rekening waarmee je betaald hebt.",
    "en": "Dear customer,|We will refund €5.00 to the account you paid with.",
    "de": "Hallo,|Wir erstatten 5,00\u00a0€ auf das Konto, mit dem du bezahlt hast.",
    "fr": "Bonjour,|Nous remboursons 5,00\u00a0€ sur le compte avec lequel vous avez payé.",
}


def _plat(html: str) -> str:  # witruimte samenvoegen; de harde spatie blijft
    return re.sub(r"[ \t\n]+", " ", html)


class CreditmailTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.original = self._factuur("MF-2026-0001", Decimal("10.83"))
        self.credit = self._factuur(
            "CN-2026-0001",
            Decimal("-5.42"),
            is_credit_note=True,
            credit_for=self.original,
            correction_reason="Eén te veel",
        )

    def _factuur(self, nummer: str, bedrag: Decimal, **extra: Any) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=nummer,
            invoice_date=date(2026, 3, 10),
            due_date=date(2026, 3, 24),
            total_excl_vat=bedrag,
            total_vat=Decimal("0"),
            total_incl_vat=bedrag,
            recipient_snapshot={"person": "Test Klant", "email": "klant@example.com"},
            **extra,
        )

    def _vul(self, tekst: str) -> str:
        snapshot = self.credit.recipient_snapshot or {}
        return tekst.format(
            cn=self.credit.invoice_number,
            nr=self.original.invoice_number,
            bakkerij=self.tenant.name,
            naam=snapshot.get("company") or snapshot.get("person"),
        )

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_directe_creditmail_in_de_documenttaal(self) -> None:
        for taal, regel in VERWACHT.items():
            onderwerp, *zinnen = regel.split("|")
            with self.subTest(taal=taal):
                CommunicationContext.objects.all().delete()
                Invoice.objects.filter(pk=self.credit.pk).update(language=taal)
                self.credit.refresh_from_db()
                mail.outbox.clear()
                with (
                    patch("orders.services.invoice_email._ensure_pdf"),
                    translation.override("de" if taal != "de" else "en"),
                ):
                    self.assertTrue(
                        factuurmail.send_credit_note_email(
                            self.credit,
                            self.original.invoice_number,
                            [{"description": "Pain (-1x)", "amount": "-5.00"}],
                        )
                    )
                bericht = mail.outbox[-1]
                assert isinstance(bericht, EmailMultiAlternatives)
                self.assertEqual(bericht.subject, self._vul(onderwerp))
                html = _plat(str(bericht.alternatives[0][0]))
                for zin in zinnen:
                    self.assertIn(self._vul(zin), html)
                self.assertIn("Pain (-1x)", html)
                self.assertIn("Eén te veel", html)

    def test_mollie_en_zonder_naam(self) -> None:
        for taal, regel in MOLLIE.items():
            aanhef, geld = regel.split("|")
            with self.subTest(taal=taal), presentatietaal(taal):
                ctx = factuurmail._build_invoice_email_context(self.credit)
                ctx.update(
                    klant_zonder_naam=True,
                    refund_via_mollie=True,
                    original_open=True,
                    credit_amount_display="5,00" if taal != "en" else "5.00",
                    original_number=self.original.invoice_number,
                )
                html = _plat(render_to_string("emails/credit_note_email.html", ctx))
                self.assertIn(aanhef, html)
                self.assertIn(geld, html)
                # Bij terugstorten via Mollie geen zin over de open factuur (zoals vroeger).
                self.assertNotIn(self._vul(VERWACHT[taal].split("|")[7]), html)

    def test_zonder_uitrol_nl(self) -> None:
        # Uitrol uit (geen vaste context): NL zoals vroeger, ook bij een FR-creditfactuur.
        Invoice.objects.filter(pk=self.credit.pk).update(language="fr")
        self.credit.refresh_from_db()
        with patch("orders.services.invoice_email._ensure_pdf"), translation.override("fr"):
            factuurmail.send_credit_note_email(self.credit, self.original.invoice_number)
        bericht = mail.outbox[-1]
        assert isinstance(bericht, EmailMultiAlternatives)
        html = _plat(str(bericht.alternatives[0][0]))
        self.assertEqual(bericht.subject, self._vul(VERWACHT["nl"].split("|")[0]))
        for zin in VERWACHT["nl"].split("|")[2:4]:
            self.assertIn(self._vul(zin), html)
        with presentatietaal("fr"):  # het onderwerp volgt de actieve (mail)taal
            onderwerp = factuurmail.creditfactuur_onderwerp(self.credit)
        self.assertEqual(onderwerp, self._vul(VERWACHT["fr"].split("|")[0]))

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_bedrag_na_eur_in_de_getalnotatie_van_de_mailtaal(self) -> None:
        """76T025 (besluit productowner 2026-11-18, 1a): "EUR"-bedragen per mailtaal, NL met komma."""
        Invoice.objects.filter(pk=self.credit.pk).update(total_incl_vat=Decimal("-1234.50"))
        verwacht = {
            "nl": ("EUR 1234,50", "EUR -1234,50"),
            "en": ("EUR 1,234.50", "EUR -1,234.50"),
            "de": ("EUR 1.234,50", "EUR -1.234,50"),
            "fr": ("EUR 1\u00a0234,50", "EUR -1\u00a0234,50"),
        }
        for taal, (totaal, regel) in verwacht.items():
            with self.subTest(taal=taal):
                CommunicationContext.objects.all().delete()
                Invoice.objects.filter(pk=self.credit.pk).update(language=taal)
                self.credit.refresh_from_db()
                mail.outbox.clear()
                with patch("orders.services.invoice_email._ensure_pdf"):
                    self.assertTrue(
                        factuurmail.send_credit_note_email(
                            self.credit,
                            self.original.invoice_number,
                            [{"description": "Taart (-1x)", "amount": "-1234.50"}],
                        )
                    )
                bericht = mail.outbox[-1]
                assert isinstance(bericht, EmailMultiAlternatives)
                html = str(bericht.alternatives[0][0])
                tekst = str(bericht.body)
                self.assertIn(f"{totaal}</td>", html)  # regel "Te crediteren"
                self.assertIn(f"{regel}</td>", html)  # gecrediteerde regel
                self.assertIn(f": {totaal}\n", tekst)
                self.assertIn(f"Taart (-1x): {regel}\n", tekst)
                self.assertNotIn("1234.50", html + tekst)
