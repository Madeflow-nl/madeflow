"""Het factuurdetail in vier talen (BO04T106 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.tests_language_factuur_api import FactuurTaalBasis

REGELS = [
    {
        "product_name": "Brood",
        "quantity": 2,
        "unit_price": "5.00",
        "tax_rate": "0.09",
        "line_total": "10.00",
    }
]
KOP = {
    "nl": ("Gesynct", "Betaling in wachtrij", "Vervaldatum ", "Verstuurd op ", "BTW-ID: NL123"),
    "en": ("Synced", "Payment queued", "Due date ", "Sent on ", "VAT ID: NL123"),
    "de": (
        "Synchronisiert",
        "Zahlung in Warteschlange",
        "Fälligkeitsdatum ",
        "Versendet am ",
        "USt-IdNr.: NL123",
    ),
    "fr": (
        "Synchronisée",
        "Paiement en file d’attente",
        "Date d’échéance ",
        "Envoyée le ",
        "N° de TVA : NL123",
    ),
}
TABEL = {
    "nl": (
        "Factuurregels",
        "Stukprijs excl. BTW",
        "Totalen",
        "Gerelateerde bestellingen",
        "KVK: 123",
    ),
    "en": (
        "Invoice lines",
        "Unit price excl. VAT",
        "Totals",
        "Related orders",
        "Chamber of Commerce no.: 123",
    ),
    "de": (
        "Rechnungspositionen",
        "Stückpreis ohne MwSt.",
        "Summen",
        "Zugehörige Bestellungen",
        "KVK-Nr.: 123",
    ),
    "fr": (
        "Lignes de facture",
        "Prix unitaire HT",
        "Totaux",
        "Commandes associées",
        "N° KVK : 123",
    ),
}
ALLEEN_NL = (
    ">Factuurregels<",
    "Stukprijs excl.",
    "Gerelateerde bestellingen",
    "Betaling in wachtrij",
    "Verstuurd op ",
)


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurDetailTaalTests(FactuurTaalBasis):
    def test_kop_klantblok_en_regels_per_taal(self) -> None:
        factuur = self.maak_factuur(
            "D-1",
            sent_at=timezone.now(),
            line_items=REGELS,
            vat_breakdown=[{"rate_display": "9%", "base": "10.00", "amount": "0.90"}],
            recipient_snapshot={
                "person": "Jan",
                "email": "jan@example.com",
                "vat_id": "NL123",
                "kvk_number": "123",
            },
            accounting_sync_status="synced",
            accounting_payment_status="pending",
        )
        bestelling = self.maak_bestelling()
        bestelling.invoice = factuur
        bestelling.save(update_fields=["invoice"])
        for taal in KOP:
            html = self.pagina(taal, reverse("orders:invoice_detail", args=[factuur.pk]))
            for regel in KOP[taal] + TABEL[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


ACTIES = {
    "nl": ("Markeer als betaald", "Herinnering sturen", "Aanmaning versturen", "Correctie maken")
    + ("De aanmaning staat klaar sinds ", "%(aantal)s herinneringen verstuurd", "Te crediteren"),
    "en": ("Mark as paid", "Send payment reminder", "Send final reminder", "Make correction")
    + ("The final reminder has been ready since ", "%(aantal)s payment reminders sent")
    + ("To credit",),
    "de": ("Als bezahlt markieren", "Zahlungserinnerung senden", "Mahnung senden")
    + ("Korrektur erstellen", "Die Mahnung liegt seit ", "%(aantal)s Zahlungserinnerungen gesendet")
    + ("Gutzuschreiben",),
    "fr": ("Marquer comme payée", "Envoyer un rappel de paiement", "Envoyer la mise en demeure")
    + ("Faire une correction", "La mise en demeure est prête depuis le ")
    + ("%(aantal)s rappels de paiement envoyés", "À créditer"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurDetailActiesTaalTests(FactuurTaalBasis):
    def test_acties_en_aanmaningstrook_per_taal(self) -> None:
        factuur = self.maak_factuur(
            "D-2",
            sent_at=timezone.now(),
            line_items=REGELS,
            reminder_count=2,
            last_reminder_sent_at=timezone.now(),
            dunning_ready_at=timezone.now(),
        )
        for taal, regels in ACTIES.items():
            html = self.pagina(taal, reverse("orders:invoice_detail", args=[factuur.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in (">Herinnering sturen<", ">Correctie maken<", "Te crediteren<"):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


FORMULIER = {
    "nl": ("Op de rekening waarmee de klant betaalde.", "Creditfactuur nu naar de klant mailen")
    + (
        "Geen e-mailadres bekend",
        "Terug naar facturen",
        "wordt automatisch teruggestort via Mollie.",
    )
    + ('placeholder="Bijv: 1 baguette niet geleverd"',),
    "en": ("To the account the customer paid with.", "Email the credit note to the customer now")
    + ("No email address known", "Back to invoices", "will be refunded automatically via Mollie.")
    + ('placeholder="E.g. 1 baguette not delivered"',),
    "de": (
        "Auf das Konto, mit dem der Kunde bezahlt hat.",
        "Gutschrift jetzt per E-Mail an den Kunden senden",
    )
    + ("Keine E-Mail-Adresse bekannt", "Zurück zu den Rechnungen")
    + ("werden automatisch über Mollie zurückerstattet.",)
    + ('placeholder="Z. B. 1 Baguette nicht geliefert"',),
    "fr": (
        "Sur le compte avec lequel le client a payé.",
        "Envoyer l’avoir au client par e-mail maintenant",
    )
    + ("Aucune adresse e-mail connue", "Retour aux factures")
    + ("seront remboursés automatiquement via Mollie.",)
    + ('placeholder="Ex. : 1 baguette non livrée"',),
}


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurDetailCorrectieTaalTests(FactuurTaalBasis):
    def test_correctieformulier_per_taal(self) -> None:
        factuur = self.maak_factuur("D-3", sent_at=timezone.now(), line_items=REGELS)
        for taal, regels in FORMULIER.items():
            html = self.pagina(taal, reverse("orders:invoice_detail", args=[factuur.pk]))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ("Terug naar facturen", "Geen e-mailadres bekend", "Bijv: 1 baguette"):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


SCRIPT = {
    "nl": ("markeerVraag: 'Factuur markeren als betaald?'", "gekopieerd: 'Gekopieerd'")
    + (
        "misgegaan: 'Er ging iets mis.'",
        "kopieerMislukt: 'Kopiëren lukte niet. De link is: %(link)s'",
    ),
    "en": ("markeerVraag: 'Mark invoice as paid?'", "gekopieerd: 'Copied'")
    + (
        "misgegaan: 'Something went wrong.'",
        "kopieerMislukt: 'Copying failed. The link is: %(link)s'",
    ),
    "de": ("markeerVraag: 'Rechnung als bezahlt markieren?'", "gekopieerd: 'Kopiert'")
    + ("misgegaan: 'Etwas ist schiefgelaufen.'",)
    + ("kopieerMislukt: 'Kopieren hat nicht geklappt. Der Link lautet: %(link)s'",),
    "fr": ("markeerVraag: 'Marquer la facture comme payée ?'", "gekopieerd: 'Copié'")
    + ("misgegaan: 'Une erreur s’est produite.'",)
    + ("kopieerMislukt: 'La copie a échoué. Le lien est : %(link)s'",),
}

SCRIPT2 = {
    "nl": "aanmaningVraag: 'Aanmaning versturen aan %(naam)s voor EUR %(bedrag)s?'",
    "en": "aanmaningVraag: 'Send final reminder to %(naam)s for EUR %(bedrag)s?'",
    "de": "aanmaningVraag: 'Mahnung an %(naam)s über EUR %(bedrag)s senden?'",
    "fr": "aanmaningVraag: 'Envoyer la mise en demeure à %(naam)s pour EUR %(bedrag)s ?'",
}
SCRIPT3 = {
    "nl": "herinneringVerstuurd: 'Herinnering verstuurd (%(nummer)se)'",
    "en": "herinneringVerstuurd: 'Payment reminder sent (#%(nummer)s)'",
    "de": "herinneringVerstuurd: 'Zahlungserinnerung gesendet (Nr. %(nummer)s)'",
    "fr": "herinneringVerstuurd: 'Rappel de paiement envoyé (n° %(nummer)s)'",
}


@override_settings(ALLOWED_HOSTS=["*"])
class FactuurDetailScriptTaalTests(FactuurTaalBasis):
    def test_meldingen_in_het_script_per_taal(self) -> None:
        factuur = self.maak_factuur("D-4", sent_at=timezone.now(), line_items=REGELS)
        for taal, regels in SCRIPT.items():
            html = self.pagina(taal, reverse("orders:invoice_detail", args=[factuur.pk]))
            for regel in (*regels, SCRIPT2[taal], SCRIPT3[taal]):
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                with self.subTest(taal=taal, nl="Gekopieerd"):
                    self.assertNotIn("'Gekopieerd'", html)
