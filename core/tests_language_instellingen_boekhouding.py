"""Instellingen, tabblad Boekhouding in vier talen (BO08T100 e.v.).

Alleen weergavetekst: de koppeling, de grootboek-mapping en alles wat naar Moneybird, SnelStart
of Exact gaat zijn niet geraakt.
"""

from __future__ import annotations

import re
from html import unescape

from django.test import override_settings
from django.urls import reverse

from orders.models import AccountingConfig
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import ProductCategory

TALEN = ("nl", "en", "de", "fr")

BASIS: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Boekhoudpakket<",
        "Kies je boekhoudpakket voor CSV-export. Geen API-koppeling nodig.",
        ">Geen gekozen<",
        ">Boekhoudexport<",
        "Exporteer facturen als CSV voor import in SnelStart of ander boekhoudpakket.",
        ">Exporteer facturen<",
        ">Opslaan<",
    ),
    "en": (
        ">Accounting software<",
        "Choose your accounting software for CSV export. No API connection needed.",
        ">None selected<",
        ">Accounting export<",
        "Export invoices as CSV for import into SnelStart or other accounting software.",
        ">Export invoices<",
        ">Save<",
    ),
    "de": (
        ">Buchhaltungssoftware<",
        "Wähle deine Buchhaltungssoftware für den CSV-Export. Keine API-Verbindung nötig.",
        ">Keine ausgewählt<",
        ">Buchhaltungsexport<",
        "Exportiere Rechnungen als CSV für den Import in SnelStart oder andere Buchhaltungssoftware.",
        ">Rechnungen exportieren<",
        ">Speichern<",
    ),
    "fr": (
        ">Logiciel comptable<",
        "Choisissez votre logiciel comptable pour l’export CSV. Aucune connexion API nécessaire.",
        ">Aucun choisi<",
        ">Export comptable<",
        "Exportez les factures en CSV pour les importer dans SnelStart ou un autre logiciel comptable.",
        ">Exporter les factures<",
        ">Enregistrer<",
    ),
}

KOPPELEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Boekhoudkoppeling<",
        ">Niet gekoppeld<",
        ">Koppelen via OAuth<",
        ">Plak je SnelStart-maatwerksleutel<",
        "Ga in SnelStart naar Beheer > Koppelingen",
        ">Verbinden<",
        ">Verbinden met SnelStart…<",
        ">Koppel deze administratie<",
        "De sleutel werkt niet. Controleer of je hem correct hebt gekopieerd uit SnelStart.",
        "Koppelen mislukt. Controleer je maatwerksleutel.",
        "We vonden %(aantal)s administraties. Kies welke je wil koppelen aan MadeFlow:",
        "BTW-tarieven opgehaald (%(aantal)s)",
    ),
    "en": (
        ">Accounting connection<",
        ">Not connected<",
        ">Connect via OAuth<",
        ">Paste your SnelStart custom-integration key<",
        "In SnelStart, go to Beheer > Koppelingen",
        ">Connect<",
        ">Connecting to SnelStart…<",
        ">Link this administration<",
        "The key does not work. Check that you copied it correctly from SnelStart.",
        "Connecting failed. Check your custom-integration key.",
        "We found %(aantal)s administrations. Choose which one to link to MadeFlow:",
        "VAT rates fetched (%(aantal)s)",
    ),
    "de": (
        ">Buchhaltungsverbindung<",
        ">Nicht verbunden<",
        ">Über OAuth verbinden<",
        ">Füge deinen SnelStart-Schlüssel für Individuallösungen ein<",
        "Gehe in SnelStart zu Beheer > Koppelingen",
        ">Verbinden<",
        ">Verbindung mit SnelStart wird hergestellt…<",
        ">Diese Administration verknüpfen<",
        "Der Schlüssel funktioniert nicht. Prüfe, ob du ihn korrekt aus SnelStart kopiert hast.",
        "Verbinden fehlgeschlagen. Prüfe deinen Schlüssel für Individuallösungen.",
        "Wir haben %(aantal)s Administrationen gefunden. Wähle, welche du mit MadeFlow verbinden möchtest:",
        "MwSt.-Sätze abgerufen (%(aantal)s)",
    ),
    "fr": (
        ">Connexion comptable<",
        ">Non connecté<",
        ">Connecter via OAuth<",
        ">Collez votre clé d’intégration sur mesure SnelStart<",
        "Dans SnelStart, allez dans Beheer > Koppelingen",
        ">Connecter<",
        ">Connexion à SnelStart…<",
        ">Associer cette administration<",
        "La clé ne fonctionne pas. Vérifiez que vous l’avez correctement copiée depuis SnelStart.",
        "Échec de la connexion. Vérifiez votre clé d’intégration sur mesure.",
        "Nous avons trouvé %(aantal)s administrations. Choisissez celle à associer à MadeFlow :",
        "Taux de TVA récupérés (%(aantal)s)",
    ),
}

GEKOPPELD: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Gekoppeld<",
        "<strong>Moneybird</strong>is gekoppeld.",
        ">Automatisch synchroniseren<",
        ">Direct na elke factuur<",
        ">Wekelijks (maandag 22:00)<",
        ">Uit (alleen handmatig via rapportage)<",
        ">Facturen automatisch boeken in Moneybird<",
        ">Test verbinding<",
        ">Rekeningen verversen<",
        ">Lijsten en oude boekingen<",
        ">Moneybird gekoppeld<",
        ">Inrichting bekijken of wijzigen<",
        ">Te betalen btw<",
        ">Kies een grootboek...<",
        ">Ververs grootboeklijst<",
        ">Koppeling opslaan<",
        ">Moneybird ontkoppelen?<",
    ),
    "en": (
        ">Connected<",
        "<strong>Moneybird</strong>is connected.",
        ">Sync automatically<",
        ">Immediately after each invoice<",
        ">Weekly (Monday 22:00)<",
        ">Off (manual only, via reports)<",
        ">Book invoices in Moneybird automatically<",
        ">Test connection<",
        ">Refresh accounts<",
        ">Lists and old entries<",
        ">Moneybird connected<",
        ">View or change setup<",
        ">VAT payable<",
        ">Choose a ledger account...<",
        ">Refresh ledger account list<",
        ">Save mapping<",
        ">Unlink Moneybird?<",
    ),
    "de": (
        ">Verbunden<",
        "<strong>Moneybird</strong>ist verbunden.",
        ">Automatisch synchronisieren<",
        ">Sofort nach jeder Rechnung<",
        ">Wöchentlich (Montag 22:00)<",
        ">Aus (nur manuell über Berichte)<",
        ">Rechnungen automatisch in Moneybird buchen<",
        ">Verbindung testen<",
        ">Konten aktualisieren<",
        ">Listen und alte Buchungen<",
        ">Moneybird verbunden<",
        ">Einrichtung ansehen oder ändern<",
        ">Zu zahlende MwSt.<",
        ">Sachkonto wählen...<",
        ">Sachkontenliste aktualisieren<",
        ">Zuordnung speichern<",
        ">Verknüpfung mit Moneybird lösen?<",
    ),
    "fr": (
        ">Connecté<",
        "<strong>Moneybird</strong>est connecté.",
        ">Synchroniser automatiquement<",
        ">Immédiatement après chaque facture<",
        ">Chaque semaine (lundi 22:00)<",
        ">Désactivée (manuel uniquement, via les rapports)<",
        ">Comptabiliser automatiquement les factures dans Moneybird<",
        ">Tester la connexion<",
        ">Actualiser les comptes<",
        ">Listes et anciennes écritures<",
        ">Moneybird connecté<",
        ">Voir ou modifier la configuration<",
        ">TVA à payer<",
        ">Choisir un compte comptable...<",
        ">Actualiser la liste des comptes comptables<",
        ">Enregistrer l’association<",
        ">Délier Moneybird ?<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBoekhoudingTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def _controleer(
        self, verwacht: dict[str, tuple[str, ...]], gelijk: frozenset[str] = frozenset()
    ) -> None:
        alle_nl = set(verwacht["nl"])
        for taal, teksten in verwacht.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten) - gelijk:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_basis(self) -> None:
        self._controleer(BASIS)

    def test_koppelen_en_snelstart(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save()
        self._controleer(KOPPELEN, frozenset({">Verbinden<"}))

    def test_gekoppeld_met_grootboek(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.bitcoin_enabled = True
        self.tenant.save()
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "mb1", "account_id": "8400", "name": "Omzet brood"}],
                "financial_accounts": [{"id": "fa1", "name": "Kas", "identifier": "kas"}],
            },
        )
        self._controleer(GEKOPPELD, frozenset({">Moneybird gekoppeld<"}))

    def test_geen_grootboeken_of_rubrieken(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save()
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        verwacht = {
            "nl": ">Geen grootboeken opgehaald<",
            "en": ">No ledger accounts fetched<",
            "de": ">Keine Sachkonten abgerufen<",
            "fr": ">Aucun compte comptable récupéré<",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._html(taal), taal)
        # "Nog geen rubrieken ingesteld" verscheen alleen bij SnelStart (geen systeemrekeningen).
        # Sinds PLAN_SNELSTART_LIJST toont SnelStart de inrichtkaart; die tekst is niet meer
        # bereikbaar en wordt hier niet meer getoetst.
