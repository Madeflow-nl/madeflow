"""Productpaneel van de winkel in vier talen (tekstbatch 46T008)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

PDF = {
    "nl": "Een pdf om te printen. Na het bestellen krijg je hem per mail. Het kost niets.",
    "en": "A printable PDF. After ordering you will receive it by email. It costs nothing.",
    "de": "Ein PDF zum Ausdrucken. Nach der Bestellung bekommst du es per E-Mail. Es kostet nichts.",
    "fr": "Un PDF à imprimer. Après la commande, vous le recevez par e-mail. C’est gratuit.",
}

PANEEL = {
    "nl": (
        'aria-label="Sluiten">',
        'href="selectedProduct.meer_info_url">Meer over dit product<',
        'va-label">Maling<',
        'aria-label="Maling"',
        'va-label">Gewicht<',
        "<span>Deze koffie is op deze datum niet te bestellen.</span>",
        'detail-section-label">Kies formaat<',
        'x-show="v.on_order">Op bestelling<',
        'detail-section-label">Extra’s<',
        'detail-section-label">Persoonlijke tekst<',
        "<span>Ik wil een persoonlijke tekst toevoegen<",
    ),
    "en": (
        'aria-label="Close">',
        'href="selectedProduct.meer_info_url">More about this product<',
        'va-label">Grind<',
        'aria-label="Grind"',
        'va-label">Weight<',
        "<span>This coffee cannot be ordered on this date.</span>",
        'detail-section-label">Choose size<',
        'x-show="v.on_order">Made to order<',
        'detail-section-label">Extras<',
        'detail-section-label">Personal text<',
        "<span>I would like to add a personal text<",
    ),
    "de": (
        'va-label">Mahlgrad<',
        'va-label">Gewicht<',
        'detail-section-label">Größe wählen<',
        'x-show="v.on_order">Auf Bestellung<',
        "<span>Ich möchte einen persönlichen Text hinzufügen<",
    ),
    "fr": (
        'va-label">Mouture<',
        'va-label">Poids<',
        "<span>Ce café ne peut pas être commandé à cette date.</span>",
        'detail-section-label">Choisir le format<',
        'detail-section-label">Suppléments<',
        'detail-section-label">Texte personnalisé<',
    ),
}

FOTO = {"nl": "Foto volgt", "en": "Photo coming soon", "de": "Foto folgt", "fr": "Photo à venir"}


REST = {
    "nl": (
        ">Jouw tekst<",
        'placeholder="bijv. Gefeliciteerd Sarah"',
        ">Lege tekst telt niet mee (geen toeslag). Tekst geldt voor alle stuks.<",
        'detail-section-label">Ingrediënten<',
        'detail-section-label">Allergenen<',
        "x-cloak>excl. BTW<",
        "? 'Niet beschikbaar' :",
        ": 'In mandje'\"",
    ),
    "en": (
        ">Your text<",
        'placeholder="e.g. Congratulations Sarah"',
        ">An empty text does not count (no surcharge). The text applies to every item.<",
        'detail-section-label">Ingredients<',
        'detail-section-label">Allergens<',
        "x-cloak>excl. VAT<",
        "? 'Not available' :",
        ": 'Add to basket'\"",
    ),
    "de": (">Dein Text<", 'detail-section-label">Zutaten<', 'detail-section-label">Allergene<'),
    "fr": (
        'placeholder="p. ex. Félicitations Sarah"',
        'detail-section-label">Ingrédients<',
        ": 'Ajouter au panier'\"",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductpaneelLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.website_theme_enabled = False
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_panel_follows_language_in_both_views(self) -> None:
        for weergave in ("raster", "rijen"):
            self.tenant.winkel_weergave = weergave
            self.tenant.save()
            cache.clear()
            for language, texts in PANEEL.items():
                with self.subTest(weergave=weergave, language=language):
                    html = self.html(language)
                    for text in texts:
                        self.assertIn(text, html)
                    self.assertIn(PDF[language], html)
                    if weergave == "rijen":
                        self.assertIn(f'winkel-geen-foto">{FOTO[language]}<', html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("fr")
        self.assertIn('detail-section-label">Kies formaat<', html)
        self.assertNotIn("Choisir le format", html)

    def test_panel_rest_follows_language(self) -> None:
        """46T009: persoonlijke tekst, ingrediënten, allergenen en de koopknop van het raster."""
        self.tenant.winkel_weergave = "raster"
        self.tenant.save()
        cache.clear()
        for language, texts in REST.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)

    def test_nutrition_table_follows_language(self) -> None:
        """46T010: voedingstabel met de EU-termen per taal; NL gelijk."""
        verwacht = {
            "nl": ("Voedingswaarden", "per 100g", "per stuk", "waarvan verzadigd vet", "Zout"),
            "en": ("Nutrition information", "per 100 g", "per item", "of which saturates", "Salt"),
            "de": ("Nährwerte", "pro 100 g", "pro Stück", "davon gesättigte Fettsäuren", "Salz"),
            "fr": (
                "Valeurs nutritionnelles",
                "pour 100 g",
                "par pièce",
                "dont acides gras saturés",
                "Sel",
            ),
        }
        for language, (kop, per100, stuk, verzadigd, zout) in verwacht.items():
            with self.subTest(language=language):
                html = self.html(language)
                self.assertIn(f'<summary class="detail-section-label">{kop}</summary>', html)
                self.assertIn(f"<th>{per100}</th>", html)
                self.assertIn(f"<th>{stuk}</th>", html)
                self.assertIn(f"<td>{verzadigd}</td>", html)
                self.assertIn(f"<td>{zout}</td>", html)
