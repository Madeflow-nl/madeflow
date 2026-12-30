"""Platte tekst van de factuurmail in de mailtaal (76T009); NL woordelijk gelijk."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import translation

from notifications.email_queue.render_language import presentatietaal

CONTEXT = {
    "klantnaam": "Jan Bakker",
    "invoice_number": "F-1",
    "total_incl_vat": "10.83",
    "is_paid": False,
    "pay_button_url": "https://pay.example/x",
    "bank_iban": "NL91ABNA0417164300",
    "bank_account_name": "Bakkerij B",
    "due_date": "1 mei 2026",
    "bakkerij_naam": "Bakkerij B",
}
VERWACHT = {
    "nl": "Beste Jan Bakker,|Bijgaand vind je factuur F-1 ter hoogte van EUR 10,83.|Betaal direct: "
    "https://pay.example/x|Betaalgegevens:|Factuurnummer: F-1|Bedrag: EUR 10,83|Vervaldatum: 1 mei "
    "2026|T.n.v.: Bakkerij B|Referentie: F-1|Met vriendelijke groet,",
    "en": "Dear Jan Bakker,|Please find attached invoice F-1 for EUR 10.83.|Pay now: "
    "https://pay.example/x|Payment details:|Invoice number: F-1|Amount: EUR 10.83|Due date: 1 mei "
    "2026|Payee: Bakkerij B|Reference: F-1|Kind regards,",
    "de": "Hallo Jan Bakker,|Anbei findest du die Rechnung F-1 über EUR 10,83.|Jetzt bezahlen: "
    "https://pay.example/x|Zahlungsdaten:|Rechnungsnummer: F-1|Betrag: EUR 10,83|Empfänger: "
    "Bakkerij B|Verwendungszweck: F-1|Viele Grüße,",
    "fr": "Bonjour Jan Bakker,|Vous trouverez ci-joint la facture F-1 d’un montant de EUR 10,83.|"
    "Payer maintenant : https://pay.example/x|Coordonnées de paiement:|Numéro de facture: F-1|"
    "Montant: EUR 10,83|Titulaire: Bakkerij B|Référence: F-1|Cordialement,",
}
BETAALD = {
    "nl": "Beste klant,|Deze factuur is reeds voldaan.",
    "en": "Dear customer,|This invoice has already been paid.",
    "de": "Hallo,|Diese Rechnung ist bereits bezahlt.",
    "fr": "Bonjour,|Cette facture a déjà été réglée.",
}


def _tekst(taal: str, **extra: object) -> str:
    # De taal van een request of medewerker mag niet doorlekken.
    with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
        return render_to_string("emails/invoice_email.txt", {**CONTEXT, **extra})


class FactuurmailTekstTaalTests(TestCase):
    def test_platte_tekst_in_de_mailtaal(self) -> None:
        for taal, regel in VERWACHT.items():
            tekst = _tekst(taal)
            for zin in regel.split("|"):
                assert zin in tekst, (taal, zin)
            assert tekst.rstrip().endswith("Bakkerij B")

    def test_betaald_en_zonder_naam(self) -> None:
        for taal, regel in BETAALD.items():
            tekst = _tekst(taal, is_paid=True, klant_zonder_naam=True)
            for zin in regel.split("|"):
                assert zin in tekst, (taal, zin)
            assert "IBAN" not in tekst

    def test_buiten_mailrender_nl(self) -> None:
        with translation.override("fr"):
            tekst = render_to_string("emails/invoice_email.txt", CONTEXT)
        for zin in VERWACHT["nl"].split("|"):
            assert zin in tekst, zin
