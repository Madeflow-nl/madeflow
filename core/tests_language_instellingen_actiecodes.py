"""Instellingen, tabblad Actiecodes in vier talen (BO08T058 e.v.).

De code zelf en de naam van het cadeauproduct zijn invoer van de bakker en blijven zoals ingevoerd.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from functools import partial

from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product
from promotions.models import PromoCode

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Actiecodes<",
        ">+ Actiecode toevoegen<",
        ">Nieuwe actiecode<",
        "Vanaf een bedrag een product cadeau, of korting:",
        "Gratis: Tarwebloem",
        "Vanaf € 50",
        " t/m ",
        "Gebruikt: 0x",
        ">Link om te delen<",
        ">Kopieer link<",
        ">Uitzetten<",
        "confirm('Actiecode verwijderen?')",
        ">Wat krijgt de klant<",
        ">Vanaf bedrag (incl. btw)<",
        ">Geldig tot en met<",
        ">Maximaal aantal keer<",
        ">Ook per post (de klant betaalt de verzending)<",
        ">Aan: klanten kunnen de code nu gebruiken<",
        ">Kies een product<",
        ">Cadeauproduct<",
        ">Gratis product<",
        ">Korting in procent<",
        ">Korting in sats (bij betalen met bitcoin)<",
        "Gaat van de producten af, nooit van de verzendkosten.",
        "Let op: bitcoin staat nog niet aan of BTCPay is niet ingesteld.",
        ">Aantal stuks<",
        "Zoveel stuks krijgt de klant gratis; ze tellen zo mee in productie en voorraad.",
    ),
    "en": (
        ">Promo codes<",
        ">+ Add promo code<",
        ">New promo code<",
        "A free product from a certain amount, or a discount:",
        "Free: Tarwebloem",
        "From €50",
        " through ",
        "Used: 0x",
        ">Link to share<",
        ">Copy link<",
        ">Turn off<",
        "confirm('Delete this promo code?')",
        ">What does the customer get<",
        ">From amount (incl. VAT)<",
        ">Valid through<",
        ">Maximum number of uses<",
        ">Also by post (the customer pays for shipping)<",
        ">On: customers can use the code now<",
        ">Choose a product<",
        ">Gift product<",
        ">Free product<",
        ">Discount as a percentage<",
        ">Discount in sats (when paying with bitcoin)<",
        "Deducted from the products, never from the shipping costs.",
        "Note: bitcoin is not switched on yet or BTCPay is not set up.",
        ">Number of items<",
        "The customer gets this many items for free; they count toward production and stock.",
    ),
    "de": (
        ">Aktionscodes<",
        ">+ Aktionscode hinzufügen<",
        ">Neuer Aktionscode<",
        "Ab einem bestimmten Betrag ein Produkt gratis oder ein Rabatt:",
        "Gratis: Tarwebloem",
        "Ab 50 €",
        " bis einschließlich ",
        "Verwendet: 0x",
        ">Link zum Teilen<",
        ">Link kopieren<",
        ">Ausschalten<",
        "confirm('Diesen Aktionscode löschen?')",
        ">Was bekommt der Kunde<",
        ">Ab Betrag (inkl. MwSt.)<",
        ">Gültig bis einschließlich<",
        ">Maximale Anzahl Verwendungen<",
        ">Auch per Post (der Kunde zahlt den Versand)<",
        ">Ein: Kunden können den Code jetzt verwenden<",
        ">Produkt auswählen<",
        ">Geschenkprodukt<",
        ">Gratisprodukt<",
        ">Rabatt in Prozent<",
        ">Rabatt in Sats (bei Zahlung mit Bitcoin)<",
        "Wird von den Produkten abgezogen, nie von den Versandkosten.",
        "Achtung: Bitcoin ist noch nicht eingeschaltet oder BTCPay ist nicht eingerichtet.",
        ">Stückzahl<",
        "So viele Stück bekommt der Kunde gratis; sie zählen automatisch in Produktion und Bestand mit.",
    ),
    "fr": (
        ">Codes promo<",
        ">+ Ajouter un code promo<",
        ">Nouveau code promo<",
        "À partir d’un certain montant, un produit offert ou une réduction :",
        "Offert : Tarwebloem",
        "À partir de 50 €",
        " inclus",
        "Utilisé : 0x",
        ">Lien à partager<",
        ">Copier le lien<",
        ">Désactiver<",
        "confirm('Supprimer ce code promo ?')",
        ">Ce que reçoit le client<",
        ">À partir du montant (TVA incluse)<",
        ">Valable jusqu’au (inclus)<",
        ">Nombre maximal d’utilisations<",
        ">Aussi par colis postal (le client paie l’expédition)<",
        ">Activé : les clients peuvent utiliser le code dès maintenant<",
        ">Choisir un produit<",
        ">Produit cadeau<",
        ">Produit offert<",
        ">Réduction en pourcentage<",
        ">Réduction en sats (pour un paiement en bitcoin)<",
        "Déduite des produits, jamais des frais d’expédition.",
        "Attention : le bitcoin n’est pas encore activé ou BTCPay n’est pas configuré.",
        ">Nombre de pièces<",
        "Le client reçoit autant de pièces gratuitement ; elles comptent ainsi dans la production et le stock.",
    ),
}

MELDINGEN: dict[str, tuple[str, ...]] = {
    "nl": (
        "Actiecode niet gevonden.",
        "Een code bestaat uit 3 tot 32 letters en cijfers.",
        "Maximaal aantal keer is minstens 1, of leeg voor onbeperkt.",
        "De einddatum moet op of na de startdatum liggen.",
        "Actiecode GRAAN5 aangemaakt.",
        "Deze code bestaat al bij jouw bakkerij.",
        "Actiecode GRAAN5 staat nu uit.",
        "Actiecode GRAAN5 verwijderd.",
    ),
    "en": (
        "Promo code not found.",
        "A code consists of 3 to 32 letters and digits.",
        "Maximum number of uses is at least 1, or empty for unlimited.",
        "The end date must be on or after the start date.",
        "Promo code GRAAN5 created.",
        "This code already exists at your bakery.",
        "Promo code GRAAN5 is now off.",
        "Promo code GRAAN5 deleted.",
    ),
    "de": (
        "Aktionscode nicht gefunden.",
        "Ein Code besteht aus 3 bis 32 Buchstaben und Ziffern.",
        "Die maximale Anzahl Verwendungen beträgt mindestens 1, oder leer für unbegrenzt.",
        "Das Enddatum muss am oder nach dem Startdatum liegen.",
        "Aktionscode GRAAN5 erstellt.",
        "Diesen Code gibt es in deiner Bäckerei bereits.",
        "Aktionscode GRAAN5 ist jetzt ausgeschaltet.",
        "Aktionscode GRAAN5 gelöscht.",
    ),
    "fr": (
        "Code promo introuvable.",
        "Un code se compose de 3 à 32 lettres et chiffres.",
        "Le nombre maximal d’utilisations est d’au moins 1, ou vide pour illimité.",
        "La date de fin doit être égale ou postérieure à la date de début.",
        "Code promo GRAAN5 créé.",
        "Ce code existe déjà dans votre boulangerie.",
        "Le code promo GRAAN5 est maintenant désactivé.",
        "Code promo GRAAN5 supprimé.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenActiecodesTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "actiecodes"})
        self.product = Product.objects.create(tenant=self.tenant, name="Tarwebloem", is_active=True)

    def _maak_code(self, code: str = "EIGEN") -> PromoCode:
        return PromoCode.objects.create(
            tenant=self.tenant,
            code=code,
            reward_product=self.product,
            min_amount_incl=Decimal("50"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
            allows_post=False,
        )

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _post(self, client: Client, **data: str) -> str:
        antwoord = client.post(self.url, data, follow=True)
        return self._toast(antwoord.content.decode())

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html)))

    def test_tab_per_taal(self) -> None:
        self._maak_code()
        alle_nl = set(TEKSTEN["nl"])
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("EIGEN", html, taal)
            if taal != "nl":
                for nl in alle_nl - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_kortingslabel_per_taal(self) -> None:
        PromoCode.objects.create(
            tenant=self.tenant,
            code="PROCENT",
            kind=PromoCode.KIND_PCT,
            discount_percentage=Decimal("5"),
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )
        verwacht = {
            "nl": "5% korting",
            "en": "5% discount",
            "de": "5% Rabatt",
            "fr": "Réduction de 5 %",
        }
        for taal, tekst in verwacht.items():
            html = self._html(taal)
            self.assertIn(tekst, html, taal)
            if taal != "nl":
                self.assertNotIn("5% korting", html, taal)

    def test_alleen_afhalen_per_taal(self) -> None:
        self._maak_code()
        verwacht = {
            "nl": "Alleen afhalen",
            "en": "Collection only",
            "de": "Nur Abholung",
            "fr": "Retrait uniquement",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._html(taal), taal)

    def test_meldingen_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            PromoCode.objects.filter(tenant=self.tenant).delete()
            ok = {
                "code": "GRAAN5",
                "reward_product": str(self.product.pk),
                "min_amount_incl": "50",
                "starts_on": "2026-05-01",
                "ends_on": "2026-11-30",
                "is_active": "on",
            }

            post = partial(self._post, client)
            tekst = MELDINGEN[taal]
            self.assertIn(tekst[0], post(action="toggle", item_id="999999"), taal)
            self.assertIn(tekst[1], post(action="create", **{**ok, "code": "a!"}), taal)
            self.assertIn(tekst[2], post(action="create", **{**ok, "max_uses": "0"}), taal)
            self.assertIn(
                tekst[3],
                post(action="create", **{**ok, "starts_on": "2026-06-01", "ends_on": "2026-05-01"}),
                taal,
            )
            self.assertIn(tekst[4], post(action="create", **ok), taal)
            self.assertIn(tekst[5], post(action="create", **ok), taal)
            promo = PromoCode.objects.get(tenant=self.tenant, code="GRAAN5")
            self.assertIn(tekst[6], post(action="toggle", item_id=str(promo.pk)), taal)
            self.assertIn(tekst[7], post(action="delete", item_id=str(promo.pk)), taal)
