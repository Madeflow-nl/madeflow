"""Betalingsherinnering trede 1 en 2: alinea's, labels en kruisingszin in de mailtaal (76T014)."""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers_invoice import render_invoice_reminder
from notifications.email_queue.render_language import presentatietaal
from orders.models import Invoice

TREDE_1 = {
    "nl": "Beste Test Klant,|hebben wij je factuur F-9 gestuurd ter hoogte van EUR 10,83.|is 10 dagen "
    "geleden verstreken.|Betaal direct|Of maak het bedrag over:|Betaalgegevens|Factuurnummer|Bedrag|"
    "Referentie|Heeft je betaling deze herinnering gekruist? Dan kun je deze mail als niet "
    "verzonden beschouwen.",
    "en": "Dear Test Klant,|we sent you invoice F-9 for EUR 10.83.|passed 10 days ago.|Pay now|Or "
    "transfer the amount:|Payment details|Invoice number|Amount|Reference|Has your payment crossed "
    "with this reminder? Then please disregard this email.",
    "de": "Hallo Test Klant,|haben wir dir die Rechnung F-9 über EUR 10,83 geschickt.|ist seit 10 "
    "Tagen überschritten.|Jetzt bezahlen|Oder überweise den Betrag:|Zahlungsdaten|Rechnungsnummer|"
    "Betrag|Verwendungszweck|Hat sich deine Zahlung mit dieser Erinnerung überschnitten?",
    "fr": "Bonjour Test Klant,|nous vous avons envoyé la facture F-9 d’un montant de EUR 10,83.|est "
    "dépassée depuis 10 jours.|Payer maintenant|Ou virez le montant :|Coordonnées de paiement|"
    "Numéro de facture|Montant|Référence|Votre paiement a croisé ce rappel ?",
}
# Trede 2, één dag over de vervaldatum: enkelvoud (NL was "1 dagen").
TREDE_2 = {
    "nl": "Eerder stuurden wij je hierover al een herinnering.|is inmiddels 1 dag verstreken. Wij "
    "verzoeken je het bedrag zo spoedig mogelijk over te maken.",
    "en": "We have already sent you a reminder about it.|passed 1 day ago. Please transfer the "
    "amount as soon as possible.",
    "de": "Wir haben dich bereits daran erinnert.|ist inzwischen seit 1 Tag überschritten. Bitte "
    "überweise den Betrag so bald wie möglich.",
    "fr": "Nous vous avons déjà envoyé un rappel à ce sujet.|est désormais dépassée depuis 1 jour. "
    "Merci de virer le montant dans les meilleurs délais.",
}


class HerinneringAlineaTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-9",
            invoice_date=timezone.localdate() - timedelta(days=24),
            due_date=timezone.localdate() - timedelta(days=10),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.83"),
            total_incl_vat=Decimal("10.83"),
            recipient_snapshot={"person": "Test Klant", "email": "klant@example.com"},
            sent_at=timezone.now(),
            payment_link_url="https://pay.example/x",
        )

    def _html(self, taal: str, trede: int) -> str:
        Invoice.objects.filter(pk=self.invoice.pk).update(language=taal)
        ids = {"invoice_id": self.invoice.pk, "reminder_stage": trede}
        with presentatietaal(taal):  # zoals de wachtrij (render_in_mail_language)
            html = render_invoice_reminder(self.tenant.pk, ids)[1]
        return re.sub(r"\s+", " ", html)

    def test_trede_1_in_de_mailtaal(self) -> None:
        for taal, regel in TREDE_1.items():
            with self.subTest(taal=taal):
                html = self._html(taal, 1)
                for zin in regel.split("|"):
                    self.assertIn(zin, html)

    def test_trede_2_met_een_dag(self) -> None:
        Invoice.objects.filter(pk=self.invoice.pk).update(
            due_date=timezone.localdate() - timedelta(days=1)
        )
        for taal, regel in TREDE_2.items():
            with self.subTest(taal=taal):
                html = self._html(taal, 2)
                for zin in regel.split("|"):
                    self.assertIn(zin, html)

    def test_zonder_naam_beste_klant(self) -> None:
        Invoice.objects.filter(pk=self.invoice.pk).update(recipient_snapshot={"email": "k@k.nl"})
        for taal, aanhef in (("nl", "Beste klant,"), ("de", "Hallo,"), ("fr", "Bonjour,")):
            with self.subTest(taal=taal):
                self.assertIn(f">{aanhef}</h2>", self._html(taal, 1))
