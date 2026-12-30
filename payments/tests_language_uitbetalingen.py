"""Het scherm Uitbetalingen in vier talen (BO04T127 en verder)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.tests_language_hulp import BestellingTaalTestCase
from payments.models import MolliePayout
from payments.payout_ack import acknowledge_payout

URL = reverse("orders:payout_uitbetalingen")
GEKOPPELD = "payments.views_payout.is_mollie_connected"

Tabel = dict[str, tuple[str, ...]]
LEEG: Tabel = {
    "nl": ("Uitbetalingen zijn nog niet gekoppeld", "Naar instellingen")
    + ("Voor uitbetalingen is de koppeling via inloggen bij Mollie nodig.",),
    "en": ("Payouts are not connected yet", "Go to settings")
    + ("Payouts need the connection made by logging in to Mollie.",),
    "de": ("Auszahlungen sind noch nicht verbunden", "Zu den Einstellungen")
    + ("Für Auszahlungen ist die Verbindung per Anmeldung bei Mollie nötig.",),
    "fr": ("Les versements ne sont pas encore connectés", "Aller aux paramètres")
    + ("Pour les versements, la connexion par identification chez Mollie est nécessaire.",),
}
# Met een ingevulde sleutel: de extra zin en de knop naar de koppeling (NL-9).
MET_SLEUTEL: Tabel = {
    "nl": ("Betalen werkt al met de sleutel die je hebt ingevuld; dit is een tweede koppeling.",)
    + ("Verbind met Mollie",),
    "en": ("Payments already work with the key you entered; this is a second connection.",)
    + ("Connect to Mollie",),
    "de": ("Bezahlen funktioniert bereits mit dem Schlüssel, den du eingegeben hast; ",)
    + ("dies ist eine zweite Verbindung.", "Mit Mollie verbinden"),
    "fr": ("Le paiement fonctionne déjà avec la clé que vous avez saisie ; ",)
    + ("il s’agit d’une deuxième connexion.", "Se connecter à Mollie"),
}
GEEN: Tabel = {
    "nl": ("Nog geen uitbetalingen opgehaald", ">Nog geen uitbetalingen<"),
    "en": ("No payouts have been fetched yet", ">No payouts yet<"),
    "de": ("Noch keine Auszahlungen abgerufen", ">Noch keine Auszahlungen<"),
    "fr": ("Aucun versement n’a encore été récupéré", ">Aucun versement pour l’instant<"),
}
LIJST: Tabel = {
    "nl": ("Uitbetaald op", "Onverklaard dit jaar:", "3 van 3 uitbetalingen", "Onderweg")
    + ("3 november t/m 4 november", "Mollie-kosten"),
    "en": ("Paid out on", "Unexplained this year:", "3 of 3 payouts", "In transit")
    + ("3 November to 4 November", "Mollie fees"),
    "de": ("Ausgezahlt am", "Unerklärt in diesem Jahr:", "3 von 3 Auszahlungen", "Unterwegs")
    + ("3 November bis 4 November", "Mollie-Gebühren"),
    "fr": ("Versé le", "Non justifié cette année :", "3 sur 3 versements", "En transit")
    + ("du 3 novembre au 4 novembre", "Frais Mollie"),
}
NL_WEG = ("Uitbetaald op", "Onverklaard dit jaar", "Blijft staan tot", "Omzet via Mollie")
DETAIL: Tabel = {
    "nl": ("Dagen in deze uitbetaling", "MadeFlow telt", "Facturen in deze uitbetaling")
    + ("Ingehouden door Mollie", "Het verschil zit op 4 november.", "Sluit met bijzonderheden")
    + ("Onverklaard verschil", "Dit klopt – niet meer melden", "Samen", "wijkt af"),
    "en": ("Days in this payout", "MadeFlow counts", "Invoices in this payout")
    + ("Withheld by Mollie", "The difference is on 4 November.", "Matches, with remarks")
    + ("Unexplained difference", "This is correct – stop reporting", "Total", "differs"),
    "de": ("Tage in dieser Auszahlung", "MadeFlow zählt", "Rechnungen in dieser Auszahlung")
    + ("Von Mollie einbehalten", "Die Differenz liegt am 4 November.", "Stimmt, mit Besonder")
    + ("Unerklärte Differenz", "Das stimmt – nicht mehr melden", "Gesamt", "weicht ab"),
    "fr": ("Jours inclus dans ce versement", "MadeFlow compte", "Factures incluses dans ce")
    + ("Retenu par Mollie", "L’écart se situe le 4 novembre.", "Concorde, avec remarques")
    + ("Écart non justifié", "C’est correct – ne plus signaler", "Total", "diffère"),
}
DETAIL_NL_WEG = (
    "Dagen in deze uitbetaling",
    "Ingehouden door Mollie",
    "Dit klopt voor",
    "Op de bank",
)


@override_settings(ALLOWED_HOSTS=["*"])
class UitbetalingenTaalTests(BestellingTaalTestCase):
    def _payouts(self) -> None:
        MolliePayout.objects.create(
            tenant=self.tenant,
            settlement_id="stl_a",
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("100.00"),
            gross_amount=Decimal("102.00"),
            cost_amount=Decimal("2.00"),
            settled_at=datetime(2026, 11, 5, 8, 0, tzinfo=UTC),
            periods={
                "matched_days": {
                    "2026-11-03": {"amount": "50.00", "settlement": "50.00"},
                    "2026-11-04": {"amount": "52.00", "settlement": "50.00"},
                }
            },
            reconciliation_status=MolliePayout.RECON_BIJZONDERHEDEN,
        )
        MolliePayout.objects.create(
            tenant=self.tenant,
            settlement_id="stl_b",
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("10.00"),
            unexplained_amount=Decimal("2.00"),
            settled_at=timezone.now(),
            reconciliation_status=MolliePayout.RECON_ONVERKLAARD,
        )
        MolliePayout.objects.create(
            tenant=self.tenant,
            settlement_id="stl_c",
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("5.00"),
            reconciliation_status=MolliePayout.RECON_ONDERWEG,
        )

    def _pagina(self, taal: str, gekoppeld: bool = True) -> str:
        with patch(GEKOPPELD, return_value=gekoppeld):
            return self.pagina(taal, URL)

    def test_lege_staten_per_taal(self) -> None:
        for taal, regels in LEEG.items():
            html = self._pagina(taal, gekoppeld=False)
            for regel in regels:
                self.assertIn(regel, html, taal)
        for taal, regels in GEEN.items():
            html = self._pagina(taal)
            for regel in regels:
                self.assertIn(regel, html, taal)

    def test_niet_gekoppeld_met_sleutel_per_taal(self) -> None:
        for taal, regels in MET_SLEUTEL.items():
            zonder = self._pagina(taal, gekoppeld=False)
            for regel in regels:
                self.assertNotIn(regel, zonder, taal)
        self.tenant.mollie_api_key = "test_Q7zkLm93xVbPa4RtY2nWs8dHcJ5uE6"
        self.tenant.save(update_fields=["mollie_api_key"])
        for taal, regels in {**LEEG, **{t: LEEG[t] + r for t, r in MET_SLEUTEL.items()}}.items():
            html = self._pagina(taal, gekoppeld=False)
            for regel in regels:
                self.assertIn(regel, html, taal)

    def test_lijst_per_taal(self) -> None:
        self._payouts()
        for taal, regels in LIJST.items():
            html = self._pagina(taal)
            for regel in regels:
                self.assertIn(regel, html, taal)
            if taal != "nl":
                for tekst in NL_WEG:
                    self.assertNotIn(tekst, html, taal)

    def test_detail_en_statuslabels_per_taal(self) -> None:
        self._payouts()
        MolliePayout.objects.filter(settlement_id="stl_a").update(
            explained_lines={"refunds": "-1.00", "chargebacks": "-2.00"},
            periods={"reconciliation": {"facturen": [{"nummer": "F-1", "bedrag": "10.00"}]}},
        )
        MolliePayout.objects.filter(settlement_id="stl_b").update(
            periods={"matched_days": {"2026-11-04": {"amount": "52.00", "settlement": "50.00"}}}
        )
        for taal, regels in DETAIL.items():
            html = self._pagina(taal)
            for regel in regels:
                self.assertIn(regel, html, taal)
            if taal != "nl":
                for tekst in DETAIL_NL_WEG:
                    self.assertNotIn(tekst, html, taal)

    def test_verklaard_en_vangnet_per_taal(self) -> None:
        self._payouts()
        self.assertIn("This difference is not tied to a single day", self._pagina("en"))
        acknowledge_payout(self.tenant, "stl_b", user=None)
        verwacht = {
            "nl": "Dit verschil is als verklaard weggezet",
            "en": "This difference has been marked as explained",
            "de": "Diese Differenz wurde als erklärt markiert",
            "fr": "Cet écart a été marqué comme justifié",
        }
        for taal, regel in verwacht.items():
            self.assertIn(regel, self._pagina(taal), taal)
