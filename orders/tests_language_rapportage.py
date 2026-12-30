"""De rapportagepagina in vier talen (BO04T116 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

KOP = {
    "nl": ("Rapportage -", "Exporteer", "Periode:", ">Rapportage CSV<", ">Integriteit<")
    + (">Uitbetalingen<", ">Omzet excl. BTW<", ">Gem. orderwaarde<", ">Brutowinst<")
    + (
        ">Kwartaal<",
        ">Jaar<",
        ">Vandaag<",
        ">Afhaaldag<",
        ">Besteldag<",
        'title="Vorige periode"',
        "Kies je boekhoudpakket</a> voor",
    ),
    "en": ("Reports -", "Export", "Period:", ">Reports CSV<", ">Integrity<")
    + (">Payouts<", ">Revenue excl. VAT<", ">Avg. order value<", ">Gross profit<")
    + (
        ">Quarter<",
        ">Year<",
        ">Today<",
        ">Pickup day<",
        ">Order day<",
        'title="Previous period"',
        "Choose your accounting package</a> for",
    ),
    "de": ("Berichte -", "Exportieren", "Zeitraum:", ">Berichte-CSV<", ">Integrität<")
    + (">Auszahlungen<", ">Umsatz exkl. MwSt.<", ">Ø Bestellwert<", ">Bruttogewinn<")
    + (
        ">Quartal<",
        ">Jahr<",
        ">Heute<",
        ">Abholtag<",
        ">Bestelltag<",
        'title="Vorheriger Zeitraum"',
        "Wähle dein Buchhaltungspaket</a>",
    ),
    "fr": ("Rapports -", "Exporter", "Période :", ">CSV des rapports<", ">Intégrité<")
    + (">Versements<", ">Chiffre d’affaires HT<", ">Valeur moy. des commandes<", ">Marge brute<")
    + (
        ">Trimestre<",
        ">Année<",
        ">Aujourd’hui<",
        ">Jour de retrait<",
        ">Jour de commande<",
        'title="Période précédente"',
        "Choisissez votre logiciel",
    ),
}
TABELLEN = {
    "nl": (
        ">Per product<",
        ">Per productgroep<",
        ">Debiteuren<",
        ">Alle locaties<",
        ">Alle betaalwijzen<",
    )
    + (
        ">Alle kanalen<",
        "Aantal <span",
        "Brutowinst <span",
        ">Aandeel<",
        "Productgroep",
        "0-30d",
        "61-90d",
    )
    + (
        "Producten in meerdere groepen tellen",
        "'Geen openstaande facturen.'",
        "'Geen omzetdata voor deze periode.'",
    ),
    "en": (
        ">By product<",
        ">By product group<",
        ">Receivables<",
        ">All locations<",
        ">All payment methods<",
    )
    + (
        ">All channels<",
        "Quantity <span",
        "Gross profit <span",
        ">Share<",
        "Product group",
        "0-30d",
        "61-90d",
    )
    + (
        "Products in multiple groups count",
        "'No outstanding invoices.'",
        "'No revenue data for this period.'",
    ),
    "de": (
        ">Pro Produkt<",
        ">Pro Produktgruppe<",
        ">Debitoren<",
        ">Alle Standorte<",
        ">Alle Zahlungsarten<",
    )
    + (
        ">Alle Kanäle<",
        "Anzahl <span",
        "Bruttogewinn <span",
        ">Anteil<",
        "Produktgruppe",
        "0-30 T.",
        "61-90 T.",
    )
    + (
        "Produkte in mehreren Gruppen zählen",
        "'Keine offenen Rechnungen.'",
        "'Keine Umsatzdaten für diesen Zeitraum.'",
    ),
    "fr": (">Par produit<", ">Par groupe de produits<", ">Débiteurs<", ">Tous les lieux<")
    + (
        ">Tous les modes de paiement<",
        ">Tous les canaux<",
        "Quantité <span",
        "Marge brute <span",
        ">Part<",
    )
    + ("Groupe de produits", "0-30 j", "61-90 j", "Les produits de plusieurs groupes comptent")
    + ("'Aucune facture en attente.'", "'Aucune donnée de chiffre d’affaires pour cette période.'"),
}
TABELLEN_ALLEEN_NL = (
    ">Per product<",
    ">Alle kanalen<",
    "Aantal <span",
    ">Aandeel<",
    "Productgroep",
)
ALLEEN_NL: tuple[str, ...] = (
    "Exporteer",
    "Periode:",
    ">Uitbetalingen<",
    ">Gem. orderwaarde<",
    ">Kwartaal<",
)
ALLEEN_NL += (">Brutowinst<", ">Afhaaldag<", ">Besteldag<")


@override_settings(ALLOWED_HOSTS=["*"])
class RapportageTaalTests(BestellingTaalTestCase):
    def test_kop_en_tegels_per_taal(self) -> None:
        for taal, regels in KOP.items():
            html = self.pagina(taal, reverse("orders:reports"))
            self.assertEqual([r for r in regels if r not in html], [], taal)
            if taal != "nl":
                self.assertEqual([t for t in ALLEEN_NL if t in html], [], taal)

    def test_tabbladen_en_tabellen_per_taal(self) -> None:
        for taal, regels in TABELLEN.items():
            html = self.pagina(taal, reverse("orders:reports"))
            self.assertEqual([r for r in regels if r not in html], [], taal)
            if taal != "nl":
                self.assertEqual([t for t in TABELLEN_ALLEEN_NL if t in html], [], taal)


MAANDEN = {
    "nl": ["Jan", "Mrt", "Mei", "Okt", "Dec"],
    "en": ["Jan", "Mar", "May", "Oct", "Dec"],
    "de": ["Jan", "Mär", "Mai", "Okt", "Dez"],
    "fr": ["janv.", "mars", "mai", "oct.", "déc."],
}
DAGEN = {
    "nl": ["Ma", "Zo"],
    "en": ["Mo", "Su"],
    "de": ["Mo", "So"],
    "fr": ["Lu", "Di"],
}
WEEK = {"nl": "Wk 10", "en": "Wk 10", "de": "KW 10", "fr": "Sem. 10"}
FOUTEN = {
    "nl": ("Geen actieve boekhoudkoppeling", "Geen boekhoudpakket gekozen"),
    "en": ("No active accounting connection", "No accounting package selected"),
    "de": ("Keine aktive Buchhaltungsanbindung", "Kein Buchhaltungspaket gewählt"),
    "fr": ("Aucune intégration comptable active", "Aucun logiciel de comptabilité sélectionné"),
}
UITBETALING = {
    "nl": ("Transactiekosten", "Chargeback", "Factuur F-1"),
    "en": ("Transaction fees", "Chargeback", "Invoice F-1"),
    "de": ("Transaktionsgebühren", "Rückbuchung", "Rechnung F-1"),
    "fr": ("Frais de transaction", "Rétrofacturation", "Facture F-1"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class RapportageMeldingenTaalTests(BestellingTaalTestCase):
    def test_grafieklabels_per_taal(self) -> None:
        from datetime import date

        from django.utils import translation

        from orders.views.reports_kpi_api import _format_bucket_label

        for taal in MAANDEN:
            with translation.override(taal):
                maanden = [
                    _format_bucket_label(date(2026, m, 1), "year") for m in (1, 3, 5, 10, 12)
                ]
                dagen = [
                    _format_bucket_label(date(2026, 3, d), "week") for d in (2, 8)
                ]  # maandag, zondag
                week = _format_bucket_label(date(2026, 3, 2), "month")
            self.assertEqual(maanden, MAANDEN[taal], taal)
            self.assertEqual(dagen, DAGEN[taal], taal)
            self.assertEqual(week, WEEK[taal], taal)

    def test_boekhoudmeldingen_per_taal(self) -> None:
        for taal, (geen_koppeling, geen_pakket) in FOUTEN.items():
            client = self.client_voor(taal)
            antwoord = client.post(reverse("orders:reports_sync"), {"period": "week", "offset": 0})
            self.assertEqual(antwoord.json()["error"], geen_koppeling, taal)
            antwoord = client.get(reverse("orders:reports_accounting_export"))
            self.assertEqual(antwoord.json()["error"], geen_pakket, taal)

    def test_uitbetalingsregels_per_taal(self) -> None:
        from decimal import Decimal
        from unittest.mock import patch

        from payments.models import MolliePayout

        MolliePayout.objects.create(
            tenant=self.tenant,
            settlement_id="stl_1",
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("100.00"),
            cost_amount=Decimal("1.50"),
            explained_lines={"chargebacks": "-2.00"},
            periods={"reconciliation": {"facturen": [{"nummer": "F-1", "bedrag": "10.00"}]}},
            reconciliation_status=MolliePayout.RECON_SLUIT,
        )
        for taal, regels in UITBETALING.items():
            with patch("payments.views_payout.is_mollie_connected", return_value=True):
                html = self.pagina(taal, reverse("orders:payout_uitbetalingen"))
            for regel in regels:
                self.assertIn(regel, html, taal)
