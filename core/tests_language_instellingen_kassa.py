"""Instellingen, tabblad Kassa in vier talen (BO08T122 e.v.).

Alleen weergavetekst: de kassa zelf, pincodes, apparaatvertrouwen en wat er wordt geboekt zijn niet geraakt.
"""

from __future__ import annotations

import re
from decimal import Decimal
from html import unescape

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from kassa.models import KassaTrustedDevice
from orders.models import FreeLinePreset
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import ProductCategory, VatCategory

INSTELLINGEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Kassa<",
        ">Kassa automatisch vergrendelen na<",
        ">Uit<",
        ">5 minuten<",
        ">10 minuten<",
        ">15 minuten<",
        'valt de kassa terug naar het pincode-slot. "Uit" = nooit automatisch.',
        ">Na elke verkoop vergrendelen<",
        "Direct na elke afgeronde verkoop terug naar het pincode-slot. Handig op een gedeelde balie-tablet.",
        ">Maximaal los bedrag aan de kassa<",
        "Het hoogste losse bedrag dat in één keer mag worden aangeslagen (anti-vingerfout). Leeg = de standaard van € 250,00.",
        ">Meld een kasverschil vanaf<",
        "Bij het tellen van de kassalade: boven dit verschil tussen de kassalade en de kassa is een reden verplicht. Leeg = de standaard van € 10,00.",
        ">Opslaan<",
    ),
    "en": (
        ">Till<",
        ">Lock the till automatically after<",
        ">Off<",
        ">5 minutes<",
        ">10 minutes<",
        ">15 minutes<",
        'the till falls back to the PIN lock. "Off" = never automatically.',
        ">Lock after every sale<",
        "Straight back to the PIN lock after every completed sale. Handy on a shared counter tablet.",
        ">Maximum custom amount at the till<",
        "The highest custom amount that may be rung up in one go (protection against typing slips). Empty = the default of € 250.00.",
        ">Report a cash difference from<",
        "When counting the cash drawer: above this difference between the drawer and the till a reason is required. Empty = the default of € 10.00.",
        ">Save<",
    ),
    "de": (
        ">Kasse<",
        ">Kasse automatisch sperren nach<",
        ">Aus<",
        ">5 Minuten<",
        ">10 Minuten<",
        ">15 Minuten<",
        "fällt die Kasse zurück auf die PIN-Sperre. „Aus“ = nie automatisch.",
        ">Nach jedem Verkauf sperren<",
        "Direkt nach jedem abgeschlossenen Verkauf zurück zur PIN-Sperre. Praktisch bei einem gemeinsam genutzten Tablet an der Theke.",
        ">Maximaler freier Betrag an der Kasse<",
        "Der höchste freie Betrag, der auf einmal eingegeben werden darf (Schutz vor Vertippern). Leer = der Standardwert von 250,00 €.",
        ">Kassendifferenz melden ab<",
        "Beim Zählen der Kassenlade: Über dieser Differenz zwischen Lade und Kasse ist eine Begründung Pflicht. Leer = der Standardwert von 10,00 €.",
        ">Speichern<",
    ),
    "fr": (
        ">Caisse<",
        ">Verrouiller automatiquement la caisse après<",
        ">Désactivé<",
        ">5 minutes<",
        ">10 minutes<",
        ">15 minutes<",
        "la caisse revient au verrouillage par code PIN. « Désactivé » = jamais automatiquement.",
        ">Verrouiller après chaque vente<",
        "Retour immédiat au verrouillage par code PIN après chaque vente terminée. Pratique sur une tablette de comptoir partagée.",
        ">Montant libre maximum en caisse<",
        "Le montant libre le plus élevé pouvant être enregistré en une fois (protection contre les erreurs de frappe). Vide = la valeur par défaut de 250,00 €.",
        ">Signaler un écart de caisse à partir de<",
        "Lors du comptage du tiroir-caisse : au-delà de cet écart entre le tiroir et la caisse, un motif est obligatoire. Vide = la valeur par défaut de 10,00 €.",
        ">Enregistrer<",
    ),
}

APPARATEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Vertrouwde apparaten<",
        'via "Onthoud mij op dit apparaat" bij het inloggen op de kassa. Raak je een apparaat kwijt? Trek het in - de pincode werkt er dan niet meer.',
        ">Apparaat<",
        "- laatst gezien ",
        ">Intrekken<",
    ),
    "en": (
        ">Trusted devices<",
        'via "Remember me on this device" when logging in at the till. Lose a device? Revoke it - the PIN no longer works there.',
        ">Device<",
        "- last seen ",
        ">Revoke<",
    ),
    "de": (
        ">Vertrauenswürdige Geräte<",
        "über „Auf diesem Gerät angemeldet bleiben“ bei der Anmeldung an der Kasse vertrauenswürdig. Gerät verloren? Widerrufe es - die PIN funktioniert dort dann nicht mehr.",
        ">Gerät<",
        "- zuletzt gesehen ",
        ">Widerrufen<",
    ),
    "fr": (
        ">Appareils de confiance<",
        "via « Se souvenir de moi sur cet appareil » lors de la connexion à la caisse. Vous perdez un appareil ? Révoquez-le - le code PIN n’y fonctionne alors plus.",
        ">Appareil<",
        "- vu pour la dernière fois le ",
        ">Révoquer<",
    ),
}

LEEG: dict[str, tuple[str, ...]] = {
    "nl": ("Nog geen vertrouwde apparaten.",),
    "en": ("No trusted devices yet.",),
    "de": ("Noch keine vertrauenswürdigen Geräte.",),
    "fr": ("Aucun appareil de confiance pour le moment.",),
}

MELDINGEN: dict[str, tuple[str, str, str]] = {
    "nl": (
        "Kassa-instellingen opgeslagen.",
        "Apparaat ingetrokken. Bestaande apparaatsessies stoppen bij hun volgende verzoek; de pincode werkt er niet meer.",
        "Apparaat niet gevonden.",
    ),
    "en": (
        "Till settings saved.",
        "Device revoked. Existing device sessions stop at their next request; the PIN no longer works there.",
        "Device not found.",
    ),
    "de": (
        "Kasseneinstellungen gespeichert.",
        "Gerät widerrufen. Bestehende Gerätesitzungen enden bei ihrer nächsten Anfrage; die PIN funktioniert dort nicht mehr.",
        "Gerät nicht gefunden.",
    ),
    "fr": (
        "Paramètres de la caisse enregistrés.",
        "Appareil révoqué. Les sessions existantes de l’appareil s’arrêtent à leur prochaine requête ; le code PIN n’y fonctionne plus.",
        "Appareil introuvable.",
    ),
}

KNOPPEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Vrije-verkoop knoppen (Diversen)<",
        '"Statiegeld 9%" of "Cadeaubon 21%". Elke knop heeft een vast BTW-tarief en een grootboekrekening voor de boekhouding.',
        ">BTW-tarief<",
        ">Grootboek<",
        ">Volgorde<",
        ">Actief<",
        ">Bijwerken<",
        ">Verwijderen<",
        ">+ Nieuwe knop<",
        ">Toevoegen<",
        "Kies de grootboek-categorie waarop deze omzet boekt (uit je boekhoudkoppeling).",
    ),
    "en": (
        ">Custom amount buttons (Miscellaneous)<",
        '"Deposit 9%" or "Gift voucher 21%". Each button has a fixed VAT rate and a ledger account for the bookkeeping.',
        ">VAT rate<",
        ">Ledger account<",
        ">Sort order<",
        ">Active<",
        ">Update<",
        ">Delete<",
        ">+ New button<",
        ">Add<",
        "Choose the ledger category this revenue is booked to (from your accounting connection).",
    ),
    "de": (
        ">Schaltflächen für freie Beträge (Verschiedenes)<",
        "„Pfand 9 %“ oder „Geschenkgutschein 21 %“. Jede Schaltfläche hat einen festen MwSt.-Satz und ein Sachkonto für die Buchhaltung.",
        ">MwSt.-Satz<",
        ">Sachkonto<",
        ">Reihenfolge<",
        ">Aktiv<",
        ">Aktualisieren<",
        ">Löschen<",
        ">+ Neue Schaltfläche<",
        ">Hinzufügen<",
        "Wähle die Sachkonto-Kategorie, auf die dieser Umsatz gebucht wird (aus deiner Buchhaltungsverbindung).",
    ),
    "fr": (
        ">Boutons de montant libre (Divers)<",
        "« Consigne 9 % » ou « Bon cadeau 21 % ». Chaque bouton a un taux de TVA fixe et un compte comptable pour la comptabilité.",
        ">Taux de TVA<",
        ">Compte comptable<",
        ">Ordre d’affichage<",
        ">Active<",
        ">Mettre à jour<",
        ">Supprimer<",
        ">+ Nouveau bouton<",
        ">Ajouter<",
        "Choisissez la catégorie comptable sur laquelle ce chiffre d’affaires est comptabilisé (issue de votre connexion comptable).",
    ),
}

KNOPPEN_ZONDER_BOEKHOUDING: dict[str, tuple[str, ...]] = {
    "nl": (
        "Grootboek-code voor je boekhouding (bijv. 8001). Verschijnt als keuzelijst zodra je boekhoudkoppeling actief is.",
    ),
    "en": (
        "Ledger code for your bookkeeping (e.g. 8001). Appears as a drop-down list as soon as your accounting connection is active.",
    ),
    "de": (
        "Sachkonto-Code für deine Buchhaltung (z. B. 8001). Erscheint als Auswahlliste, sobald deine Buchhaltungsverbindung aktiv ist.",
    ),
    "fr": (
        "Code comptable pour votre comptabilité (p. ex. 8001). Apparaît sous forme de liste dès que votre connexion comptable est active.",
    ),
}

KNOP_LEEG: dict[str, tuple[str, ...]] = {
    "nl": ("Nog geen knoppen. Voeg er hieronder een toe.",),
    "en": ("No buttons yet. Add one below.",),
    "de": ("Noch keine Schaltflächen. Füge unten eine hinzu.",),
    "fr": ("Aucun bouton pour le moment. Ajoutez-en un ci-dessous.",),
}

KNOP_MELDINGEN: dict[str, tuple[str, str, str, str]] = {
    "nl": (
        'Knop "Diversen" toegevoegd.',
        'Knop "Diversen" bijgewerkt.',
        'Knop "Diversen" verwijderd.',
        "Knop niet gevonden.",
    ),
    "en": (
        'Button "Diversen" added.',
        'Button "Diversen" updated.',
        'Button "Diversen" deleted.',
        "Button not found.",
    ),
    "de": (
        "Schaltfläche „Diversen“ hinzugefügt.",
        "Schaltfläche „Diversen“ aktualisiert.",
        "Schaltfläche „Diversen“ gelöscht.",
        "Schaltfläche nicht gefunden.",
    ),
    "fr": (
        "Bouton « Diversen » ajouté.",
        "Bouton « Diversen » mis à jour.",
        "Bouton « Diversen » supprimé.",
        "Bouton introuvable.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenKassaTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "kassa"})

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

    def test_instellingen(self) -> None:
        self._controleer(INSTELLINGEN, frozenset({">Kassa<"}))

    def test_geen_apparaten(self) -> None:
        self._controleer(LEEG)

    def test_apparaten(self) -> None:
        eigenaar = self.client_voor("nl").session["_auth_user_id"]
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user_id=int(eigenaar),
            device_token_hash="a" * 64,
            label="",
            last_seen_at=timezone.now(),
        )
        self._controleer(APPARATEN)

    def test_meldingen(self) -> None:
        for taal in ("nl", "en", "de", "fr"):
            opgeslagen, ingetrokken, onbekend = MELDINGEN[taal]
            client = self.client_voor(taal)
            invoer = {"auto_lock_after_minutes": "5", "kassatelling_meldgrens": "10.00"}
            html = unescape(
                self._toast(client.post(self.url, invoer, follow=True).content.decode())
            )
            self.assertIn(opgeslagen, html, taal)
            weg = {"action": "revoke_device", "device_id": "999999"}
            html = unescape(self._toast(client.post(self.url, weg, follow=True).content.decode()))
            self.assertIn(onbekend, html, taal)
            gebruiker = int(client.session["_auth_user_id"])
            apparaat = KassaTrustedDevice.objects.create(
                tenant=self.tenant,
                user_id=gebruiker,
                device_token_hash=f"{taal}".ljust(64, "b"),
                label="Tablet",
            )
            weg = {"action": "revoke_device", "device_id": str(apparaat.pk)}
            html = unescape(self._toast(client.post(self.url, weg, follow=True).content.decode()))
            self.assertIn(ingetrokken, html, taal)

    def _knop_voorbereiding(self) -> VatCategory:
        btw, _aangemaakt = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        return btw

    def test_knoppen_zonder_boekhouding(self) -> None:
        btw = self._knop_voorbereiding()
        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Diversen", vat_category=btw, ledger_category="8001"
        )
        self._controleer(KNOPPEN_ZONDER_BOEKHOUDING)

    def test_knoppen_met_grootboekkeuze(self) -> None:
        btw = self._knop_voorbereiding()
        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Diversen", vat_category=btw, ledger_category="8400"
        )
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        self._controleer(KNOPPEN)

    def test_geen_knoppen(self) -> None:
        self._controleer(KNOP_LEEG)

    def test_knopmeldingen(self) -> None:
        btw = self._knop_voorbereiding()
        for taal in ("nl", "en", "de", "fr"):
            toegevoegd, bijgewerkt, verwijderd, onbekend = KNOP_MELDINGEN[taal]
            client = self.client_voor(taal)
            basis = {
                "name": "Diversen",
                "vat_category": str(btw.pk),
                "ledger_category": "8001",
                "sort_order": "0",
                "is_active": "on",
            }
            html = unescape(
                self._toast(
                    client.post(
                        self.url, {**basis, "action": "preset_create"}, follow=True
                    ).content.decode()
                )
            )
            self.assertIn(toegevoegd, html, taal)
            knop = FreeLinePreset.objects.filter(tenant=self.tenant).latest("pk")
            gegevens = {**basis, "action": "preset_update", "preset_id": str(knop.pk)}
            html = unescape(
                self._toast(client.post(self.url, gegevens, follow=True).content.decode())
            )
            self.assertIn(bijgewerkt, html, taal)
            weg = {"action": "preset_delete", "preset_id": str(knop.pk)}
            html = unescape(self._toast(client.post(self.url, weg, follow=True).content.decode()))
            self.assertIn(verwijderd, html, taal)
            html = unescape(self._toast(client.post(self.url, weg, follow=True).content.decode()))
            self.assertIn(onbekend, html, taal)
