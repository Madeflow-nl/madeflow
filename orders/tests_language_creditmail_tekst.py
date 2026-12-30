"""Platte tekst van de creditmail in de mailtaal (76T011); bedragen na "EUR" per mailtaal (76T025)."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import translation

from notifications.email_queue.render_language import presentatietaal

CONTEXT = {
    "klantnaam": "Jan Bakker",
    "original_number": "F-1",
    "credit_note_number": "C-1",
    "correction_lines": [{"description": "Pain (-1x)", "amount": "-5.42"}],
    "credit_amount": "5.42",
    "original_open": True,
    "bakkerij_naam": "Bakkerij B",
}
VERWACHT = {
    "nl": "CREDITFACTUUR C-1|Beste Jan Bakker,|Wij hebben een correctie doorgevoerd op factuur F-1. "
    "Hierbij ontvang je creditfactuur C-1 van € 5,42.|Gecrediteerde regels:|Pain (-1x): EUR "
    "-5,42|Te crediteren: EUR 5,42|Wij maken € 5,42 binnenkort naar je over. Factuur F-1 betaal "
    "je gewoon volledig.|De creditfactuur zit als PDF bij deze mail.|Met vriendelijke groet,",
    "en": "CREDIT NOTE C-1|Dear Jan Bakker,|We have made a correction to invoice F-1. Here is your "
    "credit note C-1 for €5.42.|Credited lines:|Amount credited: EUR 5.42|We will transfer €5.42 "
    "to you shortly. Please pay invoice F-1 in full as usual.|The credit note is attached to this "
    "email as a PDF.|Kind regards,",
    "de": "GUTSCHRIFT C-1|Hallo Jan Bakker,|Wir haben die Rechnung F-1 korrigiert. Hier ist deine "
    "Gutschrift C-1 über 5,42 €.|Gutgeschriebene Positionen:|Gutschriftbetrag: EUR 5,42|Wir "
    "überweisen dir 5,42 € in Kürze. Die Rechnung F-1 bezahlst du wie gewohnt vollständig.|"
    "Die Gutschrift hängt als PDF an dieser Mail.|Viele Grüße,",
    "fr": "AVOIR C-1|Bonjour Jan Bakker,|Nous avons apporté une correction à la facture F-1. Voici "
    "votre avoir C-1 d’un montant de 5,42 €.|Lignes créditées:|Montant crédité: EUR 5,42|"
    "Nous vous virerons 5,42 € prochainement. Veuillez régler la facture F-1 intégralement, "
    "comme prévu.|L’avoir est joint à cet e-mail au format PDF.|Cordialement,",
}
MOLLIE = {
    "nl": "Beste klant,|Wij storten € 5,42 terug op de rekening waarmee je betaald hebt.|volledig",
    "en": "Dear customer,|We will refund €5.42 to the account you paid with.|in full",
    "de": "Hallo,|Wir erstatten 5,42 € auf das Konto, mit dem du bezahlt hast.|vollständig",
    "fr": "Bonjour,|Nous remboursons 5,42 € sur le compte avec lequel vous avez payé.|intégralement",
}


def _render(taal: str, **extra: object) -> str:
    bedrag = "5.42" if taal == "en" else "5,42"  # zoals _format_price in de mailtaal
    with presentatietaal(taal):
        return render_to_string(
            "emails/credit_note_email.txt", {**CONTEXT, "credit_amount_display": bedrag, **extra}
        )


class CreditmailTekstTaalTests(TestCase):
    def test_vier_talen(self) -> None:
        for taal, regel in VERWACHT.items():
            with self.subTest(taal=taal), translation.override("de" if taal != "de" else "en"):
                tekst = _render(taal)
                for zin in regel.split("|"):
                    self.assertIn(zin, tekst)
                self.assertTrue(tekst.rstrip().endswith("Bakkerij B"))

    def test_mollie_en_zonder_naam(self) -> None:
        for taal, regel in MOLLIE.items():
            with self.subTest(taal=taal):
                tekst = _render(taal, klant_zonder_naam=True, refund_via_mollie=True)
                *zinnen, open_zin = regel.split("|")
                for zin in zinnen:
                    self.assertIn(zin, tekst)
                self.assertNotIn(open_zin, tekst)  # bij Mollie geen zin over de open factuur

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            tekst = render_to_string(
                "emails/credit_note_email.txt", {**CONTEXT, "credit_amount_display": "5,42"}
            )
        for zin in VERWACHT["nl"].split("|"):
            self.assertIn(zin, tekst)
