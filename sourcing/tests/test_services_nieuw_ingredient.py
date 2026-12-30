"""Tests voor nieuw-ingredient-aanmaak vanuit de pakbon-review (pakbon-intake hardening C5)."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.constants import IngredientCategory
from recipes.models import Ingredient
from recipes.nutrition_data import NUTRITION_FIELDS
from sourcing.models import Levering, Leveringsregel, Supplier
from sourcing.services.match import match_regel
from sourcing.services.nieuw_ingredient import maak_en_koppel_ingredient


class MaakEnKoppelIngredientTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Eierboer C5")

    def _regel(self, ruwe_naam: str, hoeveelheid: Decimal, eenheid: str) -> Leveringsregel:
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        return Leveringsregel.objects.create(
            levering=levering, ruwe_naam=ruwe_naam, hoeveelheid=hoeveelheid, eenheid=eenheid
        )

    def test_maakt_tenant_scoped_ingredient_en_koppelt(self) -> None:
        regel = self._regel("Eieren", Decimal("30"), "stuks")

        ingredient = maak_en_koppel_ingredient(regel, naam="C5 testeieren", is_organic=True)

        self.assertEqual(ingredient.tenant, self.tenant)
        self.assertTrue(ingredient.is_organic)
        regel.refresh_from_db()
        self.assertEqual(regel.ingredient, ingredient)

    def test_stuks_profiel_berekent_massa(self) -> None:
        """30 stuks x 60 g/stuk -> netto 1800 g, terwijl de regel '30 stuks' blijft."""
        regel = self._regel("Eieren", Decimal("30"), "stuks")

        maak_en_koppel_ingredient(
            regel, naam="C5 testeieren", is_organic=True, gewicht_per_stuk_g=Decimal("60")
        )

        regel.refresh_from_db()
        self.assertEqual(regel.eenheid, "stuks")  # bonwaarheid blijft
        self.assertEqual(regel.netto_gewicht_g, Decimal("1800"))
        assert regel.ingredient is not None
        self.assertEqual(regel.ingredient.gewicht_per_stuk_g, Decimal("60"))

    def test_zonder_profiel_geen_netto(self) -> None:
        regel = self._regel("Eieren", Decimal("30"), "stuks")

        maak_en_koppel_ingredient(regel, naam="C5 testeieren")

        regel.refresh_from_db()
        self.assertIsNone(regel.netto_gewicht_g)

    def test_leert_alias_voor_volgende_keer(self) -> None:
        regel = self._regel("Eieren", Decimal("30"), "stuks")
        maak_en_koppel_ingredient(regel, naam="C5 testeieren")

        nieuwe = self._regel("Eieren", Decimal("12"), "stuks")
        self.assertIsNotNone(match_regel(nieuwe))


class PakbonIngredientAutofillTests(MadeFlowTestCase):
    """Het pakbon-pad loopt door dezelfde deur als de kennisbank en de recept-paden.

    Eerder ontstond het ingredient hier kaal (geen categorie, geen allergenen, geen voeding).
    Bij een bakkerij leverde dat een "Pindakaas" en een "Ei" zonder allergeen op; dat is
    etiket-informatie die stil ontbrak zodra zo'n ingredient in een recept belandde.
    """

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Autofill Leverancier")

    def _regel(self) -> Leveringsregel:
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        return Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Pot", hoeveelheid=Decimal("1"), eenheid="kg"
        )

    def test_allergeen_wordt_gesuggereerd(self) -> None:
        ingredient = maak_en_koppel_ingredient(self._regel(), naam="Pindakaas")

        self.assertIn("peanuts", ingredient.allergens)

    def test_nevo_voeding_wordt_ingevuld(self) -> None:
        ingredient = maak_en_koppel_ingredient(self._regel(), naam="Roomboter")

        for field in NUTRITION_FIELDS:
            self.assertIsNotNone(getattr(ingredient, field), field)

    def test_categorie_wordt_afgeleid(self) -> None:
        """Zonder categorie wordt bloem in een recept niet als bloem herkend."""
        ingredient = maak_en_koppel_ingredient(self._regel(), naam="Tarwebloem Autofill")

        self.assertEqual(ingredient.category, IngredientCategory.BLOEM)

    def test_eigen_velden_blijven_werken(self) -> None:
        """is_organic en gewicht_per_stuk_g horen bij dit pad en mogen niet verdwijnen."""
        ingredient = maak_en_koppel_ingredient(
            self._regel(),
            naam="Bio Pindakaas",
            is_organic=True,
            gewicht_per_stuk_g=Decimal("350"),
        )

        self.assertTrue(ingredient.is_organic)
        self.assertEqual(ingredient.gewicht_per_stuk_g, Decimal("350"))

    def test_onbekende_naam_blijft_leeg_zonder_fout(self) -> None:
        ingredient = maak_en_koppel_ingredient(self._regel(), naam="Kratje Onbekend")

        self.assertEqual(ingredient.allergens, [])
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(ingredient, field), field)

    def test_changelog_regel_wordt_geschreven(self) -> None:
        """De kennisbank-deur logt de aanmaak; dat gold hier eerder niet."""
        ingredient = maak_en_koppel_ingredient(self._regel(), naam="Logbare Pindakaas")

        self.assertTrue(
            Ingredient.objects.filter(pk=ingredient.pk).exists()
            and ingredient.changelog.filter(action="created").exists()
        )


class GearchiveerdeNaamgenootTests(MadeFlowTestCase):
    """Een gearchiveerde naamgenoot mag niet stil aan de regel gekoppeld worden.

    De unique-constraint is ``(tenant, name)`` en telt gearchiveerde records mee, terwijl
    ``archive_ingredient`` de naam niet wijzigt. Kwam de poort er niet aan te pas, dan gaf
    ``create_ingredient`` het oude record terug, verdwenen ``is_organic`` en
    ``gewicht_per_stuk_g`` stil, en leerde de matcher een alias naar iets dat hij nooit
    teruggeeft (die filtert op ``is_active=True``).
    """

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Archief Leverancier")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Pot roomboter",
            hoeveelheid=Decimal("1"),
            eenheid="kg",
        )
        self.gearchiveerd = Ingredient.objects.create(
            tenant=self.tenant, name="Roomboter", is_active=False
        )

    def _post(self, naam: str) -> tuple[int, dict[str, object]]:
        url = reverse(
            "sourcing:pakbon_regel_nieuw_ingredient",
            args=[self.levering.pk, self.regel.pk],
        )
        response = self.client.post(
            url,
            data=json.dumps({"naam": naam, "is_organic": True, "gewicht_per_stuk_g": None}),
            content_type="application/json",
        )
        return response.status_code, json.loads(response.content)

    def test_poort_weigert_de_gearchiveerde_naamgenoot(self) -> None:
        status, body = self._post("Roomboter")

        self.assertEqual(status, 400)
        self.assertIn("gearchiveerd", str(body["error"]))
        # De melding mag geen uitweg noemen die niet bestaat: een gearchiveerd ingredient is
        # niet te herstellen en niet te hernoemen.
        self.assertNotIn("Herstel", str(body["error"]))
        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.ingredient)
        self.gearchiveerd.refresh_from_db()
        self.assertFalse(self.gearchiveerd.is_organic)

    def test_poort_weigert_de_actieve_naamgenoot_met_suggestie(self) -> None:
        """Bestaand gedrag: een actieve naamgenoot geeft een suggestie om te koppelen."""
        self.gearchiveerd.is_active = True
        self.gearchiveerd.save(update_fields=["is_active"])

        status, body = self._post("roomboter")

        self.assertEqual(status, 400)
        self.assertEqual(body["suggestie_ingredient_id"], self.gearchiveerd.pk)

    def test_service_weigert_fail_closed_als_de_poort_wordt_overgeslagen(self) -> None:
        """Vangnet voor een caller die de buitendeur niet passeert (ADR-0002 regel 2)."""
        with self.assertRaises(ValueError):
            maak_en_koppel_ingredient(self.regel, naam="Roomboter", is_organic=True)

        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.ingredient)

    def test_race_geeft_400_en_geen_500(self) -> None:
        """De service-ValueError hoort als nette 400 terug te komen, niet als serverfout."""
        with patch(
            "sourcing.views_review.maak_en_koppel_ingredient",
            side_effect=ValueError("'Roomboter' bestaat al; koppel dat ingredient."),
        ):
            status, body = self._post("Iets Nieuws")

        self.assertEqual(status, 400)
        self.assertIn("bestaat al", str(body["error"]))
