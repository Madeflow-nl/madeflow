"""De 14 EU-allergenen in vier talen (BO09T001, BO09T002).

Webshop en backoffice tonen de namen in de taal van het scherm. De Nederlandse constante, de
zoektermen, de service-uitvoer en alles wat wordt bewaard of afgedrukt blijft Nederlands, ook
binnen een verzoek met een andere actieve taal.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.template import Context, Template
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from core.allergen_labels import allergeen_label, allergeen_labels
from core.allergen_service import check_allergen_hints, suggest_allergens_for_name
from core.constants import EU_ALLERGEN_CODES, EU_ALLERGEN_HINTS, EU_ALLERGEN_LABELS
from core.test_base import TwoTenantTestCase
from orders.tests_language_hulp import BestellingTaalTestCase
from products.forms import ProductAdminForm
from products.models import Product, ProductPrice
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.payload_io import build_payload_from_recipe
from recipes.services.recipe_allergens import aggregate_recipe_allergens

TALEN = ("nl", "en", "de", "fr")

# code: (nl, en, de, fr). Officiële namen uit bijlage II van Verordening (EU) nr. 1169/2011 in de
# korte vorm van het Nederlandse label.
ALLERGENEN = {
    "gluten": ("Gluten", "Gluten", "Gluten", "Gluten"),
    "crustaceans": ("Schaaldieren", "Crustaceans", "Krebstiere", "Crustacés"),
    "eggs": ("Eieren", "Eggs", "Eier", "Œufs"),
    "fish": ("Vis", "Fish", "Fisch", "Poissons"),
    "peanuts": ("Pinda's", "Peanuts", "Erdnüsse", "Arachides"),
    "soy": ("Soja", "Soybeans", "Soja", "Soja"),
    "milk": ("Melk", "Milk", "Milch", "Lait"),
    "nuts": ("Noten", "Nuts", "Schalenfrüchte", "Fruits à coque"),
    "celery": ("Selderij", "Celery", "Sellerie", "Céleri"),
    "mustard": ("Mosterd", "Mustard", "Senf", "Moutarde"),
    "sesame": ("Sesam", "Sesame", "Sesam", "Sésame"),
    "sulphites": ("Sulfiet", "Sulphites", "Sulfite", "Sulfites"),
    "lupin": ("Lupine", "Lupin", "Lupinen", "Lupin"),
    "molluscs": ("Weekdieren", "Molluscs", "Weichtiere", "Mollusques"),
}
# Waar de vertaling echt gelijk is aan het Nederlandse woord (taal, code). Alles hierbuiten moet
# van het Nederlands verschillen.
GELIJK_AAN_NEDERLANDS = {
    ("en", "gluten"),
    ("de", "gluten"),
    ("fr", "gluten"),
    ("de", "soy"),
    ("fr", "soy"),
    ("de", "sesame"),
}
CODES_MET_VOORBEELD = ["gluten", "milk", "nuts", "sulphites"]


def _namen(taal: str, codes: list[str]) -> list[str]:
    positie = TALEN.index(taal)
    return [ALLERGENEN[code][positie] for code in codes]


def _json_script(html: str, script_id: str) -> Any:
    treffer = re.search(rf'<script id="{script_id}" type="application/json">(.*?)</script>', html)
    assert treffer, script_id
    return json.loads(treffer.group(1))


class AllergeennamenTests(SimpleTestCase):
    def test_alle_veertien_codes_staan_in_de_tabel(self) -> None:
        self.assertEqual(len(ALLERGENEN), 14)
        self.assertEqual(set(ALLERGENEN), set(EU_ALLERGEN_CODES))

    def test_nederlandse_constante_is_woordelijk_gelijk(self) -> None:
        for code, namen in ALLERGENEN.items():
            with self.subTest(code=code):
                self.assertEqual(EU_ALLERGEN_LABELS[code], namen[0])

    def test_vertaling_per_taal(self) -> None:
        for taal in TALEN:
            with translation.override(taal):
                for code, namen in ALLERGENEN.items():
                    with self.subTest(taal=taal, code=code):
                        self.assertEqual(allergeen_label(code), namen[TALEN.index(taal)])

    def test_elke_taal_heeft_veertien_verschillende_niet_lege_namen(self) -> None:
        for taal in TALEN:
            with translation.override(taal):
                namen = [allergeen_label(code) for code in EU_ALLERGEN_CODES]
            with self.subTest(taal=taal):
                self.assertTrue(all(naam.strip() for naam in namen))
                self.assertEqual(len(set(namen)), 14)

    def test_alleen_de_vastgelegde_uitzonderingen_zijn_gelijk_aan_het_nederlands(self) -> None:
        gelijk = set()
        for taal in ("en", "de", "fr"):
            with translation.override(taal):
                for code in EU_ALLERGEN_CODES:
                    if allergeen_label(code) == EU_ALLERGEN_LABELS[code]:
                        gelijk.add((taal, code))
        self.assertEqual(gelijk, GELIJK_AAN_NEDERLANDS)

    def test_onbekende_code_komt_ongewijzigd_terug_en_lijst_slaat_hem_over(self) -> None:
        with translation.override("de"):
            self.assertEqual(allergeen_label("onbekend"), "onbekend")
            self.assertEqual(allergeen_labels(["milk", "onbekend", "gluten"]), ["Milch", "Gluten"])

    def test_templatefilter_volgt_de_taal(self) -> None:
        sjabloon = Template("{% load core_tags %}{{ code|allergeen_label }}")
        for taal in TALEN:
            with translation.override(taal):
                self.assertEqual(
                    sjabloon.render(Context({"code": "molluscs"})),
                    ALLERGENEN["molluscs"][TALEN.index(taal)],
                )

    def test_zoektermen_blijven_nederlandse_trefwoorden(self) -> None:
        """De hints zijn trefwoorden voor Nederlandse ingrediënttekst, geen getoonde tekst."""
        with translation.override("de"):
            self.assertEqual(
                EU_ALLERGEN_HINTS["gluten"][:7],
                ("tarwe", "rogge", "gerst", "haver", "spelt", "kamut", "bloem"),
            )
            self.assertEqual(
                EU_ALLERGEN_HINTS["crustaceans"], ("garnaal", "kreeft", "krab", "scampi")
            )


@override_settings(ALLOWED_HOSTS=["*"])
class WebshopAllergeenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Notenbrood Proef",
            allergens=CODES_MET_VOORBEELD,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("4.50"),
        )

    def _labels(self, taal: str) -> list[str]:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        rijen = data["results"] if isinstance(data, dict) else data
        rij = next(r for r in rijen if r["id"] == self.product.pk)
        self.assertEqual(rij["allergens"], CODES_MET_VOORBEELD)
        labels: list[str] = rij["allergen_labels"]
        return labels

    def test_productpagina_toont_de_namen_per_taal(self) -> None:
        for taal in TALEN:
            with self.subTest(taal=taal):
                self.assertEqual(self._labels(taal), _namen(taal, CODES_MET_VOORBEELD))

    def test_nederlands_is_woordelijk_gelijk(self) -> None:
        self.assertEqual(self._labels("nl"), ["Gluten", "Melk", "Noten", "Sulfiet"])

    def test_bewaarde_codes_veranderen_niet(self) -> None:
        self._labels("de")
        self.product.refresh_from_db()
        self.assertEqual(self.product.allergens, CODES_MET_VOORBEELD)


@override_settings(ALLOWED_HOSTS=["*"])
class BackofficeAllergeenTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Notenbrood Proef", allergens=CODES_MET_VOORBEELD
        )

    def test_productformulier_toont_alle_veertien_per_taal(self) -> None:
        for taal in TALEN:
            html = self.pagina(taal, reverse("products:create"))
            config = _json_script(html, "form-config")
            with self.subTest(taal=taal):
                self.assertEqual(
                    [(a["code"], a["label"]) for a in config["allergens"]],
                    [(c, ALLERGENEN[c][TALEN.index(taal)]) for c in EU_ALLERGEN_CODES],
                )

    def test_productscherm_api_geeft_de_namen_per_taal(self) -> None:
        url = reverse("api:product-manage-detail", args=[self.product.pk])
        for taal in TALEN:
            response = self.client_voor(taal).get(url)
            self.assertEqual(response.status_code, 200)
            with self.subTest(taal=taal):
                self.assertEqual(
                    response.json()["allergen_labels"], _namen(taal, CODES_MET_VOORBEELD)
                )

    def test_ingredientenlijst_toont_alle_veertien_per_taal(self) -> None:
        for taal in TALEN:
            html = self.pagina(taal, reverse("recipes:ingredient_list"))
            labels = _json_script(html, "allergens-data")
            with self.subTest(taal=taal):
                self.assertEqual(
                    [(a["code"], a["label"]) for a in labels],
                    [(c, ALLERGENEN[c][TALEN.index(taal)]) for c in EU_ALLERGEN_CODES],
                )

    def _recept(self) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Notenbrood", final_weight=Decimal("500")
        )
        for volgorde, (naam, codes) in enumerate(
            (("Proefmeel", ["gluten"]), ("Proefboter", ["milk", "nuts"]))
        ):
            ingredient = Ingredient.objects.create(
                tenant=self.tenant, name=naam, category="overig", allergens=codes
            )
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ingredient,
                percentage=Decimal("50"),
                input_mode="pct",
                display_order=volgorde,
            )
        return recept

    def test_receptdetail_en_koppelvenster_tonen_de_namen_per_taal(self) -> None:
        recept = self._recept()
        codes = ["gluten", "milk", "nuts"]
        for taal in TALEN:
            with self.subTest(taal=taal):
                detail = self.client_voor(taal).get(
                    reverse("recipes:api_recipe_detail", args=[recept.pk])
                )
                self.assertEqual(detail.status_code, 200)
                zijpaneel = detail.json()["aggregated_allergens"]
                self.assertEqual([a["code"] for a in zijpaneel], codes)
                self.assertEqual([a["label"] for a in zijpaneel], _namen(taal, codes))
                zoek = self.client_voor(taal).get(reverse("recipes:api_recipe_search"))
                rij = next(r for r in zoek.json() if r["id"] == recept.pk)
                self.assertEqual(rij["allergens"], codes)
                self.assertEqual([a["label"] for a in rij["allergen_labels"]], _namen(taal, codes))

    def test_geen_nederlands_in_de_vertaalde_schermen(self) -> None:
        for taal in ("en", "de", "fr"):
            html = self.pagina(taal, reverse("products:create"))
            config = _json_script(html, "form-config")
            labels = {a["label"] for a in config["allergens"]}
            with self.subTest(taal=taal):
                for code, namen in ALLERGENEN.items():
                    if (taal, code) not in GELIJK_AAN_NEDERLANDS:
                        self.assertNotIn(namen[0], labels)


class NederlandsBlijftTests(BestellingTaalTestCase):
    """Etiketten, PDF's, prints, exports, mails en bewaarde waarden blijven Nederlands.

    Er is geen etiket-, PDF-, print-, export- of mailpad dat de allergeennamen uit de constante
    gebruikt (zie de inventaris in BACKOFFICE_BATCHES.md). De plekken die de Nederlandse namen
    wel afleveren, zijn hier onder een actieve taal ``de`` gecontroleerd.
    """

    def _recept(self) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Notenbrood", final_weight=Decimal("500")
        )
        ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="Proefmeel", category="overig", allergens=["gluten", "milk"]
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=ingredient,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        return recept

    def test_service_en_rekenmotor_blijven_nederlands(self) -> None:
        recept = self._recept()
        with translation.override("de"):
            service = aggregate_recipe_allergens(recept)
            payload = build_payload_from_recipe(recept, quantity=1, piece_weight=Decimal("100"))
            motor = compute_full_result(payload).allergens
        self.assertEqual([a["label"] for a in service["allergens"]], ["Gluten", "Melk"])
        self.assertEqual([a.label for a in motor.allergens], ["Gluten", "Melk"])

    def test_beheermelding_voor_de_operator_blijft_nederlands(self) -> None:
        with translation.override("de"):
            hints = check_allergen_hints("Tarwebloem en melk", [])
            suggesties = suggest_allergens_for_name("Tarwebloem")
        gluten = next(h for h in hints if h.code == "gluten")
        self.assertEqual(gluten.label, "Gluten")
        self.assertEqual(
            gluten.hint, "Ingrediënten bevatten 'tarwe' maar Gluten is niet aangevinkt."
        )
        melk = next(h for h in hints if h.code == "milk")
        self.assertEqual(melk.label, "Melk")
        self.assertEqual(suggesties[0]["label"], "Gluten")

    def test_beheerformulier_keuzes_blijven_nederlands(self) -> None:
        with translation.override("de"):
            keuzes = dict(ProductAdminForm().fields["allergens"].choices)  # type: ignore[attr-defined]
        self.assertEqual(keuzes["milk"], "Melk")
        self.assertEqual(keuzes["molluscs"], "Weekdieren")

    def test_opslag_van_een_product_met_actieve_taal_de_blijft_codes(self) -> None:
        with translation.override("de"):
            product = Product.objects.create(
                tenant=self.tenant, name="Duits Proefbrood", allergens=["milk", "gluten"]
            )
            labels = allergeen_labels(product.allergens)
        product.refresh_from_db()
        self.assertEqual(product.allergens, ["gluten", "milk"])
        self.assertEqual(labels, ["Gluten", "Milch"])

    def test_alleen_schermen_gebruiken_de_vertaalhulp(self) -> None:
        """Bewaker: geen etiket-, PDF-, print-, export- of mailpad haalt de vertaalde namen op."""
        wortel = Path(__file__).resolve().parents[1]
        gebruikers = set()
        for pad in wortel.rglob("*.py"):
            relatief = pad.relative_to(wortel).as_posix()
            if relatief.startswith((".venv", "node_modules", ".bo-vertalen", "docs")):
                continue
            if "tests" in pad.name or pad.name.startswith("test_"):
                continue
            if "from core.allergen_labels import" in pad.read_text(encoding="utf-8"):
                gebruikers.add(relatief)
        self.assertEqual(
            gebruikers,
            {
                "api/serializers/product_mgmt.py",
                "api/serializers/webshop_catalog.py",
                "core/templatetags/core_tags.py",
                "products/views.py",
                "recipes/services/ingredient_voorstel.py",  # alleen de modal Nieuw ingrediënt (scherm)
                "recipes/services/recipe_detail_context.py",
                "recipes/views/list_detail.py",
                "recipes/views/recipe_read.py",
            },
        )
