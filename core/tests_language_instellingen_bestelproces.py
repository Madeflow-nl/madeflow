"""Instellingen, tabblad Bestelproces en de kaart Verzenden via MyParcel in vier talen (BO08T063 e.v.).

Wat de bakker zelf invoert (verzendteksten, synoniemen, ondertekening) en de tekst van de mails
zelf blijven zoals ingevoerd.
"""

from __future__ import annotations

import re
from html import unescape

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Wat bied je aan<",
        ">Verzendkosten (incl. btw)<",
        ">Besteltijden<",
        ">0 dagen<",
        ">1 dag<",
        ">2 dagen<",
        ">Extra telt mee in je limieten<",
        ">Vakantie en sluitingen<",
        ">Naar Mededelingen<",
        ">Ophaalpunt — zelf afrekenen via QR<",
        ">Upsell categorie<",
        ">Bezorgen en verzenden<",
        ">Ja, de klant kiest een dag<",
        ">Nee, gewoon op de post<",
        ">Eerst dag en afhaalpunt kiezen (vers, op bestelling)<",
        ">Verzenddagen<",
        ">ma<",
        ">zo<",
        ">Volgt de webshop<",
        ">Webshop (standaard)<",
        ">Verzendsoorten<",
        ">Pakket (incl. btw)<",
        ">Brievenbuspakje aanbieden<",
        ">gram<",
        ">Maximaal gewicht per pakket<",
        ">Mails bij verzenden<",
        ">Ingepakt-mail<",
        'Gaat weg als je op "Ingepakt" klikt.',
        ">Terug naar onze standaardtekst<",
        ">Altijd aan<",
        ">Winkelweergave<",
        ">Raster: alle producten onder elkaar<",
        ">Woorden die hetzelfde betekenen<",
        ">Eigen pagina per product<",
        ">Winkel nog dicht<",
        ">Je winkel is open. Zet hem dicht als je nog wilt inrichten voor klanten erin kunnen.<",
        ">Zet de winkel dicht<",
    ),
    "en": (
        ">What do you offer<",
        ">Shipping cost (incl. VAT)<",
        ">Order times<",
        ">0 days<",
        ">1 day<",
        ">2 days<",
        ">Extra counts towards your limits<",
        ">Holidays and closures<",
        ">Go to Announcements<",
        ">Self-service point — pay yourself via QR<",
        ">Upsell category<",
        ">Delivery and shipping<",
        ">Yes, the customer picks a day<",
        ">No, simply by post<",
        ">First pick a day and collection point (fresh, made to order)<",
        ">Shipping days<",
        ">Mon<",
        ">Sun<",
        ">Follows the webshop<",
        ">Webshop (default)<",
        ">Shipping types<",
        ">Parcel (incl. VAT)<",
        ">Offer letterbox parcel<",
        ">grams<",
        ">Maximum weight per parcel<",
        ">Emails when shipping<",
        ">Packed email<",
        'Sent when you click "Mark as packed".',
        ">Back to our default text<",
        ">Always on<",
        ">Shop display<",
        ">Grid: all products below each other<",
        ">Words that mean the same<",
        ">Own page per product<",
        ">Shop still closed<",
        ">Your shop is open. Close it if you still want to set things up before customers can get in.<",
        ">Close the shop<",
    ),
    "de": (
        ">Was bietest du an<",
        ">Versandkosten (inkl. MwSt.)<",
        ">Bestellzeiten<",
        ">0 Tage<",
        ">1 Tag<",
        ">2 Tage<",
        ">Extra zählt zu deinen Limits<",
        ">Urlaub und Schließungen<",
        ">Zu den Mitteilungen<",
        ">Selbstbedienungspunkt — selbst bezahlen per QR<",
        ">Upsell-Kategorie<",
        ">Lieferung und Versand<",
        ">Ja, der Kunde wählt einen Tag<",
        ">Nein, einfach per Post<",
        ">Zuerst Tag und Abholstelle wählen (frisch, auf Bestellung)<",
        ">Versandtage<",
        ">Mo<",
        ">So<",
        ">Folgt dem Webshop<",
        ">Webshop (Standard)<",
        ">Versandarten<",
        ">Paket (inkl. MwSt.)<",
        ">Briefkastenpäckchen anbieten<",
        ">Gramm<",
        ">Maximalgewicht pro Paket<",
        ">Mails beim Versand<",
        ">Verpackt-Mail<",
        "Wird versendet, wenn du auf „Als verpackt melden“ klickst.",
        ">Zurück zu unserem Standardtext<",
        ">Immer ein<",
        ">Shop-Darstellung<",
        ">Raster: alle Produkte untereinander<",
        ">Wörter mit gleicher Bedeutung<",
        ">Eigene Seite pro Produkt<",
        ">Shop noch geschlossen<",
        ">Dein Shop ist geöffnet. Schließe ihn, wenn du ihn noch einrichten möchtest, bevor Kunden hineinkönnen.<",
        ">Shop schließen<",
    ),
    "fr": (
        ">Que proposez-vous<",
        ">Frais de livraison (TVA incluse)<",
        ">Horaires de commande<",
        ">0 jour<",
        ">1 jour<",
        ">2 jours<",
        ">Le supplément compte dans vos limites<",
        ">Congés et fermetures<",
        ">Aller aux annonces<",
        ">Point libre-service — paiement par QR<",
        ">Catégorie d’upsell<",
        ">Livraison et expédition<",
        ">Oui, le client choisit un jour<",
        ">Non, simplement par colis postal<",
        ">D’abord choisir le jour et le point de retrait (frais, sur commande)<",
        ">Jours d’expédition<",
        ">lun<",
        ">dim<",
        ">Suit la boutique en ligne<",
        ">Boutique en ligne (par défaut)<",
        ">Types d’expédition<",
        ">Colis (TVA incluse)<",
        ">Proposer le colis boîte aux lettres<",
        ">grammes<",
        ">Poids maximal par colis<",
        ">E-mails lors de l’expédition<",
        ">E-mail d’emballage<",
        "Envoyé lorsque vous cliquez sur « Marquer comme emballée ».",
        ">Revenir à notre texte par défaut<",
        ">Toujours activé<",
        ">Affichage de la boutique<",
        ">Grille : tous les produits les uns sous les autres<",
        ">Mots qui ont le même sens<",
        ">Page dédiée par produit<",
        ">Boutique encore fermée<",
        ">Votre boutique est ouverte. Fermez-la si vous voulez encore l’aménager avant que les clients puissent y entrer.<",
        ">Fermer la boutique<",
    ),
}

MELDINGEN: dict[str, tuple[str, str, str, str]] = {
    "nl": (
        "De winkel is dicht. Bezoekers gaan naar je eigen website.",
        "Vul een prijs in voor het brievenbuspakje.",
        "Ongeldige waarde voor gratis verzenddrempel",
        "Kies minstens één verzenddag.",
    ),
    "en": (
        "The shop is closed. Visitors go to your own website.",
        "Enter a price for the letterbox parcel.",
        "Invalid value for free shipping threshold",
        "Choose at least one shipping day.",
    ),
    "de": (
        "Der Shop ist geschlossen. Besucher werden auf deine eigene Website weitergeleitet.",
        "Gib einen Preis für das Briefkastenpäckchen ein.",
        "Ungültiger Wert für die Grenze für kostenlosen Versand",
        "Wähle mindestens einen Versandtag.",
    ),
    "fr": (
        "La boutique est fermée. Les visiteurs sont redirigés vers votre propre site web.",
        "Saisissez un prix pour le colis boîte aux lettres.",
        "Valeur invalide pour le seuil de livraison gratuite",
        "Choisissez au moins un jour d’expédition.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBestelprocesTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def test_tab_per_taal(self) -> None:
        alle_nl = set(TEKSTEN["nl"])
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_fulfilment_keuzes_per_taal(self) -> None:
        verwacht = {
            "nl": "Alleen afhalen",
            "en": "Collection only",
            "de": "Nur Abholung",
            "fr": "Retrait uniquement",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(f">{tekst}<", self._html(taal), taal)

    def test_meldingen_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            tekst = MELDINGEN[taal]
            antwoord = client.post(reverse("orders:winkel_dicht"), {"actie": "dicht"}, follow=True)
            self.assertIn(tekst[0], self._toast(antwoord.content.decode()), taal)
            client.post(reverse("orders:winkel_dicht"), {"actie": "open"})
            antwoord = client.post(
                self.url,
                {"verzendsoorten_kaart": "1", "brievenbuspakje_aan": "on"},
                follow=True,
            )
            self.assertIn(tekst[1], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(self.url, {"free_shipping_threshold": "abc"}, follow=True)
            self.assertIn(tekst[2], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url,
                {"bezorgdag_kiezen": "versturen", "verzenden_kaart": "1"},
                follow=True,
            )
            self.assertIn(tekst[3], self._toast(antwoord.content.decode()), taal)

    def test_vervoerderkaart_per_taal(self) -> None:
        url = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})
        verwacht = {
            "nl": (">Verzenden via MyParcel<", ">Niet gekoppeld<", ">API-key<", ">Koppelen<"),
            "en": (">Shipping via MyParcel<", ">Not connected<", ">API key<", ">Connect<"),
            "de": (">Versand über MyParcel<", ">Nicht verbunden<", ">API-Key<", ">Verbinden<"),
            "fr": (
                ">Expédition via MyParcel<",
                ">Non connecté<",
                ">Clé API<",
                ">Connecter<",
            ),
        }
        for taal, teksten in verwacht.items():
            html = unescape(re.sub(r">\s+", ">", re.sub(r"\s*<", "<", self.pagina(taal, url))))
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                self.assertNotIn(">Niet gekoppeld<", html, taal)
