"""Instellingen, tabblad Betalingen in vier talen (BO08T111 e.v.).

Alleen weergavetekst: sleutels, tokens, webhooks, OAuth en wat naar Mollie of BTCPay gaat zijn niet geraakt.
"""

from __future__ import annotations

import re
from html import unescape
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.models import PickupLocation
from orders.tests_language_hulp import BestellingTaalTestCase
from payments.models import MollieTerminal, TenantPaymentSettings

BASIS: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Betalingen<",
        ">Minimum bedrag voor online betalen<",
        "Onder dit bedrag betaalt klant bij ophalen. Voorkomt Mollie-transactiekosten op kleine wijzigingen.",
        ">Opslaan<",
        ">Automatische incasso<",
        ">Uit<",
        "Automatische incasso is niet aangezet voor je bakkerij. Neem contact op met MadeFlow als je vaste bestellingen automatisch wilt laten afschrijven.",
    ),
    "en": (
        ">Payments<",
        ">Minimum amount for online payment<",
        "Below this amount the customer pays on collection. Avoids Mollie transaction fees on small changes.",
        ">Save<",
        ">Direct debit<",
        ">Off<",
        "Direct debit has not been enabled for your bakery. Contact MadeFlow if you want recurring orders to be debited automatically.",
    ),
    "de": (
        ">Zahlungen<",
        ">Mindestbetrag für Online-Zahlung<",
        "Unter diesem Betrag zahlt der Kunde bei der Abholung. Vermeidet Mollie-Transaktionsgebühren bei kleinen Änderungen.",
        ">Speichern<",
        ">Lastschrift<",
        ">Aus<",
        "Lastschrift ist für deine Bäckerei nicht aktiviert. Wende dich an MadeFlow, wenn du wiederkehrende Bestellungen automatisch abbuchen lassen möchtest.",
    ),
    "fr": (
        ">Paiements<",
        ">Montant minimum pour le paiement en ligne<",
        "En dessous de ce montant, le client paie au retrait. Évite les frais de transaction Mollie sur les petites modifications.",
        ">Enregistrer<",
        ">Prélèvement automatique<",
        ">Désactivé<",
        "Le prélèvement automatique n’est pas activé pour votre boulangerie. Contactez MadeFlow si vous souhaitez que les commandes récurrentes soient prélevées automatiquement.",
    ),
}

PINTERMINAL: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Pinterminal<",
        'Aan de kassa kies je dan "Pin" en de terminal doet de rest.',
        ">Actief<",
        "PAX A920 · Locatie: Winkel",
        ">Ontkoppelen<",
        ">Zoek mijn terminals<",
        ">Zoeken…<",
        ">✓ Gekoppeld<",
        ">Al gekoppeld<",
        ">Koppel<",
        "Maak eerst een ophaallocatie aan om een terminal te kunnen koppelen.",
    ),
    "en": (
        ">Card terminal<",
        'At the till you then choose "Card" and the terminal does the rest.',
        ">Active<",
        "PAX A920 · Location: Winkel",
        ">Unlink<",
        ">Find my terminals<",
        ">Searching…<",
        ">✓ Linked<",
        ">Already linked<",
        ">Link<",
        "First create a collection point so you can link a terminal.",
    ),
    "de": (
        ">Kartenterminal<",
        "An der Kasse wählst du dann „Karte“ und das Terminal erledigt den Rest.",
        ">Aktiv<",
        "PAX A920 · Standort: Winkel",
        ">Verknüpfung lösen<",
        ">Meine Terminals suchen<",
        ">Suche läuft…<",
        ">✓ Verknüpft<",
        ">Bereits verknüpft<",
        ">Verknüpfen<",
        "Lege zuerst einen Abholort an, um ein Terminal verknüpfen zu können.",
    ),
    "fr": (
        ">Terminal de paiement<",
        "En caisse, vous choisissez alors « Carte » et le terminal fait le reste.",
        ">Active<",
        "PAX A920 · Lieu : Winkel",
        ">Délier<",
        ">Rechercher mes terminaux<",
        ">Recherche…<",
        ">✓ Associé<",
        ">Déjà associé<",
        ">Associer<",
        "Créez d’abord un point de retrait pour pouvoir associer un terminal.",
    ),
}

MOLLIE_VERLOPEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Mollie-uitbetalingen<",
        ">Fout<",
        ">Verbind opnieuw<",
        "Koppeling verlopen - verbind opnieuw.",
    ),
    "en": (">Mollie payouts<", ">Error<", ">Reconnect<", "Connection expired - reconnect."),
    "de": (
        ">Mollie-Auszahlungen<",
        ">Fehler<",
        ">Erneut verbinden<",
        "Verbindung abgelaufen - bitte erneut verbinden.",
    ),
    "fr": (
        ">Versements Mollie<",
        ">Erreur<",
        ">Reconnecter<",
        "Connexion expirée - reconnectez-vous.",
    ),
}

MOLLIE_GEKOPPELD: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Gekoppeld<",
        "Je Mollie is gekoppeld via inloggen.",
        "Laatste ophaal: ",
        ">Test verbinding<",
        ">Testen...<",
        "Weet je zeker dat je de Mollie-koppeling wilt ontkoppelen?",
        "Verbinding succesvol!",
        "Verbinding mislukt",
        "Test mislukt",
        "Ontkoppelen mislukt",
    ),
    "en": (
        ">Connected<",
        "Your Mollie is connected via login.",
        "Last fetched: ",
        ">Test connection<",
        ">Testing...<",
        "Are you sure you want to unlink the Mollie connection?",
        "Connection successful!",
        "Connection failed",
        "Test failed",
        "Unlinking failed",
    ),
    "de": (
        ">Verbunden<",
        "Dein Mollie ist per Anmeldung verbunden.",
        "Zuletzt abgerufen: ",
        ">Verbindung testen<",
        ">Teste...<",
        "Möchtest du die Mollie-Verknüpfung wirklich lösen?",
        "Verbindung erfolgreich!",
        "Verbindung fehlgeschlagen",
        "Test fehlgeschlagen",
        "Verknüpfung lösen fehlgeschlagen",
    ),
    "fr": (
        ">Connecté<",
        "Votre compte Mollie est connecté par identification.",
        "Dernière récupération : ",
        ">Tester la connexion<",
        ">Test en cours...<",
        "Voulez-vous vraiment dissocier la connexion Mollie ?",
        "Connexion réussie !",
        "Échec de la connexion",
        "Échec du test",
        "Échec de la dissociation",
    ),
}

MOLLIE_HANDMATIG: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Handmatig gekoppeld<",
        "Je uitbetalingen lopen via een handmatig token.",
        "Verbinden via inloggen is de nettere route en ververst zichzelf.",
        ">Verbind met Mollie<",
    ),
    "en": (
        ">Connected manually<",
        "Your payouts run via a manual token.",
        "Connecting via login is the cleaner route and refreshes itself.",
        ">Connect to Mollie<",
    ),
    "de": (
        ">Manuell verbunden<",
        "Deine Auszahlungen laufen über ein manuelles Token.",
        "Die Verbindung per Anmeldung ist der sauberere Weg und aktualisiert sich selbst.",
        ">Mit Mollie verbinden<",
    ),
    "fr": (
        ">Connecté manuellement<",
        "Vos versements passent par un jeton manuel.",
        "La connexion par identification est la voie la plus propre et se renouvelle d’elle-même.",
        ">Se connecter à Mollie<",
    ),
}

MOLLIE_NIET: dict[str, tuple[str, ...]] = {
    "nl": (">Niet gekoppeld<", "Koppel je Mollie om je uitbetalingen automatisch op te halen."),
    "en": (">Not connected<", "Connect your Mollie to fetch your payouts automatically."),
    "de": (
        ">Nicht verbunden<",
        "Verbinde dein Mollie, um deine Auszahlungen automatisch abzurufen.",
    ),
    "fr": (
        ">Non connecté<",
        "Connectez votre compte Mollie pour récupérer automatiquement vos versements.",
    ),
}

INCASSO_KLAAR: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Beschikbaar<",
        "Je kunt een vaste bestelling op automatische incasso zetten. De klant bevestigt via een mail en betaalt de eerste keer via iDEAL;",
    ),
    "en": (
        ">Available<",
        "You can set a recurring order to direct debit. The customer confirms by email and pays the first time via iDEAL;",
    ),
    "de": (
        ">Verfügbar<",
        "Du kannst eine wiederkehrende Bestellung auf Lastschrift stellen. Der Kunde bestätigt per E-Mail und zahlt das erste Mal per iDEAL;",
    ),
    "fr": (
        ">Disponible<",
        "Vous pouvez mettre une commande récurrente en prélèvement automatique. Le client confirme par e-mail et paie la première fois par iDEAL ;",
    ),
}

INCASSO_PROFIEL: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Niet beschikbaar op je Mollie-profiel<",
        "Zet dat aan in je Mollie-dashboard; het kan even duren voor Mollie het goedkeurt.",
    ),
    "en": (
        ">Not available on your Mollie profile<",
        "Enable that in your Mollie dashboard; it may take a while before Mollie approves it.",
    ),
    "de": (
        ">Auf deinem Mollie-Profil nicht verfügbar<",
        "Aktiviere das in deinem Mollie-Dashboard; es kann etwas dauern, bis Mollie es freigibt.",
    ),
    "fr": (
        ">Non disponible sur votre profil Mollie<",
        "Activez-les dans votre tableau de bord Mollie ; cela peut prendre un peu de temps avant que Mollie ne les approuve.",
    ),
}

BTCPAY_NIET: dict[str, tuple[str, ...]] = {
    "nl": (
        "Koppel je eigen BTCPay-store om bitcoin als betaalmethode aan te bieden. Klanten betalen rechtstreeks naar jouw wallet; de omzet blijft in euro.",
        ">Server-URL<",
        ">Store-ID<",
        ">Webhook-secret<",
        "Store-scoped Greenfield API-key, alleen invoice-rechten.",
        "Het secret van de webhook die op de BTCPay-store is ingesteld.",
        ">Koppelen<",
    ),
    "en": (
        "Connect your own BTCPay store to offer bitcoin as a payment method. Customers pay directly to your wallet; revenue stays in euros.",
        ">Server URL<",
        ">Store ID<",
        ">Webhook secret<",
        "Store-scoped Greenfield API key, invoice permissions only.",
        "The secret of the webhook set up on the BTCPay store.",
        ">Connect<",
    ),
    "de": (
        "Verbinde deinen eigenen BTCPay-Store, um Bitcoin als Zahlungsmethode anzubieten. Kunden zahlen direkt an dein Wallet; der Umsatz bleibt in Euro.",
        ">Server-URL<",
        ">Store-ID<",
        ">Webhook-Secret<",
        "Auf den Store beschränkter Greenfield-API-Key, nur mit Invoice-Rechten.",
        "Das Secret des Webhooks, der im BTCPay-Store eingerichtet ist.",
        ">Verbinden<",
    ),
    "fr": (
        "Connectez votre propre store BTCPay pour proposer le bitcoin comme moyen de paiement. Les clients paient directement vers votre portefeuille ; le chiffre d’affaires reste en euros.",
        ">URL du serveur<",
        ">ID du store<",
        ">Secret du webhook<",
        "Clé API Greenfield limitée au store, droits sur les invoices uniquement.",
        "Le secret du webhook configuré sur le store BTCPay.",
        ">Connecter<",
    ),
}

BTCPAY_GEKOPPELD: dict[str, tuple[str, ...]] = {
    "nl": (
        "Bitcoin-betalingen lopen via je eigen BTCPay-store op<strong>https://btcpay.voorbeeld.nl</strong>. Klanten betalen rechtstreeks naar jouw wallet.",
        ">Test verbinding<",
        "Weet je zeker dat je de BTCPay-koppeling wilt verwijderen?",
        ">Node-sleutel (optioneel)<",
        'placeholder="Nog niet ingesteld"',
        'Maak hem in BTCPay eerst met alleen "View lightning node"; werkt dat niet, dan met "Use lightning node". Leeg opslaan verwijdert hem weer.',
        ">Node-sleutel opslaan<",
    ),
    "en": (
        "Bitcoin payments run through your own BTCPay store at<strong>https://btcpay.voorbeeld.nl</strong>. Customers pay directly to your wallet.",
        ">Test connection<",
        "Are you sure you want to remove the BTCPay connection?",
        ">Node key (optional)<",
        'placeholder="Not set yet"',
        'In BTCPay, first create it with only "View lightning node"; if that does not work, use "Use lightning node". Saving it empty removes it again.',
        ">Save node key<",
    ),
    "de": (
        "Bitcoin-Zahlungen laufen über deinen eigenen BTCPay-Store unter<strong>https://btcpay.voorbeeld.nl</strong>. Kunden zahlen direkt an dein Wallet.",
        ">Verbindung testen<",
        "Möchtest du die BTCPay-Verbindung wirklich entfernen?",
        ">Node-Schlüssel (optional)<",
        'placeholder="Noch nicht gesetzt"',
        "Erstelle ihn in BTCPay zuerst nur mit „View lightning node“; funktioniert das nicht, dann mit „Use lightning node“. Leer speichern entfernt ihn wieder.",
        ">Node-Schlüssel speichern<",
    ),
    "fr": (
        "Les paiements en bitcoin passent par votre propre store BTCPay à l’adresse<strong>https://btcpay.voorbeeld.nl</strong>. Les clients paient directement vers votre portefeuille.",
        ">Tester la connexion<",
        "Voulez-vous vraiment supprimer la connexion BTCPay ?",
        ">Clé de nœud (facultative)<",
        'placeholder="Pas encore définie"',
        "Dans BTCPay, créez-la d’abord avec « View lightning node » seulement ; si cela ne fonctionne pas, avec « Use lightning node ».",
        ">Enregistrer la clé de nœud<",
    ),
}


# Verhuisd van de tab Bestelproces (PLAN_BACKOFFICE_OPRUIMEN COMMIT_16b).
BETAALWIJZES: dict[str, tuple[str, ...]] = {
    "nl": (">Betaalwijzes per klantgroep<", "Afrekenen bij afhalen", "Online betalen"),
    "en": (">Payment methods per customer group<", "Pay on collection", "Pay online"),
    "de": (">Zahlungsarten pro Kundengruppe<", "Bei Abholung bezahlen", "Online bezahlen"),
    "fr": (">Modes de paiement par groupe de clients<", "Payer au retrait", "Payer en ligne"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBetalingenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})
        self.instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)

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

    def _mollie_sleutel(self) -> None:
        self.tenant.mollie_api_key = "test_abcdefghijklmnopqrstuvwxyz123456"
        self.tenant.save()

    def test_betaalwijzes_per_klantgroep(self) -> None:
        for taal, teksten in BETAALWIJZES.items():
            html = " ".join(self.pagina(taal, self.url).split())
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))

    def test_basis(self) -> None:
        self._controleer(BASIS)

    def test_pinterminal_met_gekoppelde_terminal(self) -> None:
        self._mollie_sleutel()
        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=winkel,
            mollie_terminal_id="term_1",
            label="Toonbank",
            brand="PAX",
            model_naam="A920",
            last_status="active",
            last_seen_at=timezone.now(),
        )
        self._controleer(PINTERMINAL, frozenset({">Offline<"}))

    def test_mollie_verlopen(self) -> None:
        self._mollie_sleutel()
        self.instellingen.mollie_oauth_status = "error"
        self.instellingen.save()
        self._controleer(MOLLIE_VERLOPEN)

    def test_mollie_gekoppeld(self) -> None:
        self._mollie_sleutel()
        self.instellingen.mollie_oauth_status = "connected"
        self.instellingen.mollie_oauth_last_sync_at = timezone.now()
        self.instellingen.save()
        self._controleer(MOLLIE_GEKOPPELD)

    def test_mollie_handmatig_en_niet_gekoppeld(self) -> None:
        self._mollie_sleutel()
        self.instellingen.mollie_settlements_token = "tok_handmatig"  # noqa: S105
        self.instellingen.save()
        self._controleer(MOLLIE_HANDMATIG)
        self.instellingen.mollie_settlements_token = ""
        self.instellingen.save()
        self._controleer(MOLLIE_NIET)

    def test_incasso_beschikbaar_en_niet_op_profiel(self) -> None:
        self._mollie_sleutel()
        self.tenant.direct_debit_enabled = True
        self.tenant.save()
        with patch("payments.services_direct_debit.verify_direct_debit_ready", return_value=True):
            self._controleer(INCASSO_KLAAR)
        with patch("payments.services_direct_debit.verify_direct_debit_ready", return_value=False):
            self._controleer(INCASSO_PROFIEL)

    def test_btcpay_niet_gekoppeld(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save()
        self._controleer(BTCPAY_NIET, frozenset({">Server-URL<", ">Store-ID<"}))

    def test_btcpay_gekoppeld(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save()
        self.instellingen.btcpay_server_url = "https://btcpay.voorbeeld.nl"
        self.instellingen.btcpay_store_id = "store123"
        self.instellingen.btcpay_api_key = "sleutel"
        self.instellingen.btcpay_webhook_secret = "geheim"  # noqa: S105
        self.instellingen.save()
        self._controleer(BTCPAY_GEKOPPELD)
        self.instellingen.btcpay_lightning_api_key = "node"
        self.instellingen.save()
        for taal, tekst in {
            "nl": 'placeholder="Ingesteld, vul in om te vervangen"',
            "en": 'placeholder="Set, fill in to replace"',
            "de": 'placeholder="Gesetzt, zum Ersetzen ausfüllen"',
            "fr": 'placeholder="Définie, saisissez pour remplacer"',
        }.items():
            self.assertIn(tekst, self._html(taal), taal)
        # De sleutels zelf worden nooit getoond.
        self.assertNotIn("geheim", self._html("en"))
