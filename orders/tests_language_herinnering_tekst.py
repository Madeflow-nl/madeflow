"""Platte tekst van de betalingsherinnering in de mailtaal (76T015); aanmaning ook (76T022)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers_invoice import render_invoice_reminder
from notifications.email_queue.render_language import presentatietaal
from orders.models import Invoice

TREDE_1 = {
    "nl": "Beste Test Klant,|hebben wij je factuur F-9 gestuurd ter hoogte van EUR 10,83.|is 10 dagen "
    "geleden verstreken.|Betaal direct: https://pay.example/x|Betaalgegevens:|Factuurnummer: F-9|"
    "Bedrag: EUR 10,83|Referentie: F-9|Heeft je betaling deze herinnering gekruist?|Met vriendelijke "
    "groet,",
    "en": "Dear Test Klant,|we sent you invoice F-9 for EUR 10.83.|passed 10 days ago.|Pay now: "
    "https://pay.example/x|Payment details:|Invoice number: F-9|Amount: EUR 10.83|Reference: F-9|"
    "Has your payment crossed with this reminder?|Kind regards,",
    "de": "Hallo Test Klant,|haben wir dir die Rechnung F-9 über EUR 10,83 geschickt.|ist seit 10 "
    "Tagen überschritten.|Jetzt bezahlen: https://pay.example/x|Zahlungsdaten:|Rechnungsnummer: F-9|"
    "Betrag: EUR 10,83|Verwendungszweck: F-9|Hat sich deine Zahlung mit dieser Erinnerung "
    "überschnitten?|Viele Grüße,",
    "fr": "Bonjour Test Klant,|nous vous avons envoyé la facture F-9 d’un montant de EUR 10,83.|est "
    "dépassée depuis 10 jours.|Payer maintenant : https://pay.example/x|Coordonnées de paiement:|"
    "Numéro de facture: F-9|Montant: EUR 10,83|Référence: F-9|Votre paiement a croisé ce rappel ?|"
    "Cordialement,",
}
TREDE_2 = {
    "nl": "Eerder stuurden wij je hierover al een herinnering.|is inmiddels 10 dagen verstreken.",
    "en": "We have already sent you a reminder about it.|Please transfer the amount as soon as",
    "de": "Wir haben dich bereits daran erinnert.|Bitte überweise den Betrag so bald wie möglich.",
    "fr": "Nous vous avons déjà envoyé un rappel à ce sujet.|Merci de virer le montant dans les",
}
AANMANING = (
    "Beste Test Klant,",
    "Ondanks onze eerdere herinneringen hebben wij factuur F-9 van",
    "Wij verzoeken je het openstaande bedrag binnen 14 dagen na dagtekening van deze aanmaning te "
    "voldoen.",
    "Betaalgegevens:",
    "Heb je vragen over deze factuur, of wil je een betalingsregeling bespreken? Neem gerust "
    "contact met ons op.",
    "Heeft je betaling deze aanmaning gekruist? Dan kun je deze mail als niet verzonden beschouwen.",
    "Met vriendelijke groet,",
)
VREEMD = {  # één zin per taal; de rest staat in tests_services_language_herinnering (76T022)
    "en": "We ask you to pay the outstanding amount within 14 days of the date of this reminder.",
    "de": "Hat sich deine Zahlung mit dieser Mahnung überschnitten?",
    "fr": "N’hésitez pas à nous contacter.",
}


class HerinneringTekstTaalTests(MadeFlowTestCase):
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

    def _tekst(self, taal: str, trede: int) -> str:
        Invoice.objects.filter(pk=self.invoice.pk).update(language=taal)
        ids = {"invoice_id": self.invoice.pk, "reminder_stage": trede}
        with presentatietaal(taal):  # zoals de wachtrij (render_in_mail_language)
            return render_invoice_reminder(self.tenant.pk, ids)[2]

    def test_trede_1_en_2_in_de_mailtaal(self) -> None:
        for taal, regel in TREDE_1.items():
            with self.subTest(taal=taal):
                tekst = self._tekst(taal, 1)
                for zin in regel.split("|"):
                    self.assertIn(zin, tekst)
                tweede = self._tekst(taal, 2)
                for zin in TREDE_2[taal].split("|"):
                    self.assertIn(zin, tweede)

    def test_aanmaning_in_de_mailtaal(self) -> None:
        nl = self._tekst("nl", 3)
        for zin in AANMANING:
            self.assertIn(zin, nl)
        for taal, zin in VREEMD.items():
            with self.subTest(taal=taal):
                tekst = self._tekst(taal, 3)
                self.assertIn(zin, tekst)
                for nl_zin in AANMANING:
                    self.assertNotIn(nl_zin, tekst)
