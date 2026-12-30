"""Instellingen, tabblad Prijscategorieën en de betaalopties bij Locaties in vier talen (BO08T080 e.v.).

Namen van prijscategorieën zijn invoer van de bakker en blijven zoals ingevoerd.
"""

from __future__ import annotations

import re
from decimal import Decimal
from functools import partial
from html import unescape

from django.test import Client, override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import PriceCategory

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Prijscategorieën<",
        ">+ Nieuwe prijscategorie<",
        ">Nieuwe prijscategorie<",
        ">Broncategorie (afgeleid)<",
        ">Geen (eigen prijzen)<",
        ">Kortingspercentage<",
        ">Toon inclusief BTW<",
        "Prijzen excl. BTW",
        "Volgorde: 3",
        "Gratis verzending vanaf: €50",
        "Minimaal bestelbedrag: €20",
        "Bezorgmodus: Alleen bezorgen",
        "Dag kiezen bij bezorgen: op de post",
        "Besteltijd-cutoff: 10:30",
        "Besteltijd: 1 dag vooraf",
        "Afgeleid van: Standaard −15,00%",
        ">Reset prijzen<",
        ">Ook variant-prijzen meenemen",
        "Leeg = standaard van de bakkerij (niet ingesteld)",
        "Instelling van de bakkerij (Alleen afhalen)",
    ),
    "en": (
        ">Price categories<",
        ">+ New price category<",
        ">New price category<",
        ">Source category (derived)<",
        ">None (own prices)<",
        ">Discount percentage<",
        ">Show including VAT<",
        "Prices excl. VAT",
        "Order: 3",
        "Free shipping from: €50",
        "Minimum order amount: €20",
        "Delivery mode: Delivery only",
        "Pick a day for delivery: by post",
        "Order cut-off time: 10:30",
        "Order time: 1 day in advance",
        "Derived from: Standaard −15.00%",
        ">Reset prices<",
        ">Include variant prices too",
        "Empty = bakery default (not set)",
        "Bakery setting (Collection only)",
    ),
    "de": (
        ">Preiskategorien<",
        ">+ Neue Preiskategorie<",
        ">Neue Preiskategorie<",
        ">Quellkategorie (abgeleitet)<",
        ">Keine (eigene Preise)<",
        ">Rabattprozentsatz<",
        ">Inklusive MwSt. anzeigen<",
        "Preise exkl. MwSt.",
        "Reihenfolge: 3",
        "Kostenloser Versand ab: 50,00 €",
        "Mindestbestellwert: 20,00 €",
        "Lieferart: Nur Lieferung",
        "Tag bei Lieferung wählen: per Post",
        "Bestellschluss: 10:30",
        "Bestellzeit: 1 Tag im Voraus",
        "Abgeleitet von: Standaard −15,00 %",
        ">Preise zurücksetzen<",
        ">Variantenpreise ebenfalls einbeziehen",
        "Leer = Standard der Bäckerei (nicht festgelegt)",
        "Einstellung der Bäckerei (Nur Abholung)",
    ),
    "fr": (
        ">Catégories de prix<",
        ">+ Nouvelle catégorie de prix<",
        ">Nouvelle catégorie de prix<",
        ">Catégorie source (dérivée)<",
        ">Aucune (prix propres)<",
        ">Pourcentage de réduction<",
        ">Afficher TVA comprise<",
        "Prix hors TVA",
        "Ordre : 3",
        "Livraison gratuite à partir de : 50,00 €",
        "Montant minimum de commande : 20,00 €",
        "Mode de livraison : Livraison uniquement",
        "Choix du jour pour la livraison : par colis postal",
        "Heure limite de commande : 10:30",
        "Heure de commande : 1 jour à l’avance",
        "Dérivé de : Standaard −15,00 %",
        ">Réinitialiser les prix<",
        ">Inclure aussi les prix des variantes",
        "Vide = valeur par défaut de la boulangerie (non défini)",
        "Paramètre de la boulangerie (Retrait uniquement)",
    ),
}

MELDINGEN: dict[str, tuple[str, str, str, str, str]] = {
    "nl": (
        'Prijscategorie "Horeca" aangemaakt.',
        "Prijscategorie niet gevonden.",
        "De standaardcategorie kan niet verwijderd worden.",
        "Alleen afgeleide categorieën kunnen gereset worden.",
        'Prijscategorie "Horeca" verwijderd.',
    ),
    "en": (
        'Price category "Horeca" created.',
        "Price category not found.",
        "The default category cannot be deleted.",
        "Only derived categories can be reset.",
        'Price category "Horeca" deleted.',
    ),
    "de": (
        "Preiskategorie „Horeca“ erstellt.",
        "Preiskategorie nicht gefunden.",
        "Die Standardkategorie kann nicht gelöscht werden.",
        "Nur abgeleitete Kategorien können zurückgesetzt werden.",
        "Preiskategorie „Horeca“ gelöscht.",
    ),
    "fr": (
        "Catégorie de prix « Horeca » créée.",
        "Catégorie de prix introuvable.",
        "La catégorie par défaut ne peut pas être supprimée.",
        "Seules les catégories dérivées peuvent être réinitialisées.",
        "Catégorie de prix « Horeca » supprimée.",
    ),
}

BETAALOPTIES: dict[str, tuple[str, str]] = {
    "nl": (">Online betalen<", ">Afrekenen bij afhalen<"),
    "en": (">Pay online<", ">Pay on collection<"),
    "de": (">Online bezahlen<", ">Bei Abholung bezahlen<"),
    "fr": (">Payer en ligne<", ">Payer au retrait<"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenPrijscategorieenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "prijscategorieen"})
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        self.afgeleid = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            display_order=3,
            display_incl_vat=False,
            free_shipping_threshold=Decimal("50"),
            minimum_order_amount=Decimal("20"),
            fulfilment_mode="delivery_only",
            bezorgdag_kiezen=False,
            cutoff_time="10:30",
            order_cutoff_days=1,
            source_category=self.price_category,
            discount_percentage=Decimal("15"),
            allowed_payment_methods=["mollie", "cod"],
        )
        self.price_category.name = "Standaard"
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["name", "allowed_payment_methods"])

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _post(self, client: Client, data: dict[str, str]) -> str:
        antwoord = client.post(self.url, data, follow=True)
        return self._toast(antwoord.content.decode())

    def _html(self, taal: str, url: str | None = None) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, url or self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def test_tab_per_taal(self) -> None:
        alle_nl = set(TEKSTEN["nl"])
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Zakelijk", html, taal)
            if taal != "nl":
                for nl in alle_nl - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_meldingen_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            PriceCategory.objects.filter(tenant=self.tenant, name="Horeca").delete()
            tekst = MELDINGEN[taal]

            post = partial(self._post, client)
            uit = post(
                {"action": "create", "name": "Horeca", "display_order": "1", "is_active": "on"}
            )
            self.assertIn(tekst[0], unescape(uit), taal)
            self.assertIn(tekst[1], post({"action": "update", "category_id": "999999"}), taal)
            self.assertIn(
                tekst[2],
                post({"action": "delete", "category_id": str(self.price_category.pk)}),
                taal,
            )
            self.assertIn(
                tekst[3],
                post({"action": "reset_derived", "category_id": str(self.price_category.pk)}),
                taal,
            )
            horeca = PriceCategory.objects.get(tenant=self.tenant, name="Horeca")
            self.assertIn(
                tekst[4],
                unescape(post({"action": "delete", "category_id": str(horeca.pk)})),
                taal,
            )

    def test_betaalopties_bij_locaties_per_taal(self) -> None:
        url = reverse("core:settings_tab", kwargs={"tab": "locaties"})
        for taal, (online, afhalen) in BETAALOPTIES.items():
            html = self._html(taal, url)
            self.assertIn(online, html, taal)
            self.assertIn(afhalen, html, taal)
            if taal != "nl":
                self.assertNotIn(BETAALOPTIES["nl"][0], html, taal)
                self.assertNotIn(BETAALOPTIES["nl"][1], html, taal)
