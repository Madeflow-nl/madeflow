"""Regressietests voor de koude blik op receptversies B1-B5 (26 nov 2026)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import FrozenTimeMixin
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeIngredient
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.batch_yield import stuksgewicht_uit
from recipes.services.calc.verlies import verliesfactor
from recipes.services.recept_in_gebruik import gevolgen_van, neem_in_gebruik
from recipes.services.recept_proef import bewaar_proef, gooi_proef_weg, maak_proef
from recipes.services.recept_versie import NAAM_BUITEN_HET_SCHERM
from recipes.services.recipe_calc import resolve_recipe_loss
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.tests.test_services_recept_versie import VersieBasis


class ReviewTests(FrozenTimeMixin, VersieBasis):
    def _structuur(self, water: str = "70") -> dict[str, object]:
        return {
            "name": "V-brood",
            "input_mode": "gram",
            # Het scherm in procenten (R6g): na een herstel staat er geen oude gram meer naast het
            # % (P1), dus een meegestuurde gram van een andere batch zou als getypt tellen.
            "ingredient_inputs": [
                IngredientInput("V-bloem", Decimal("100"), Decimal("3800"), "pct", True),
                IngredientInput("V-water", Decimal(water), Decimal("2660"), "pct", display_order=1),
            ],
            "component_inputs": [
                ComponentInput(
                    child_recipe_id=self.desem.pk,
                    role="voorbereiding",
                    amount_grams=Decimal("939"),
                    percentage=Decimal("24.71"),
                )
            ],
            "preparation_steps": [{"instruction": "Kneden", "duration_minutes": 10}],
        }

    # 1. Live gewijzigd buiten de versies om
    def test_live_wijziging_wordt_basis_van_een_nieuwe_proef(self) -> None:
        maak_proef(self.brood, "eerste")  # v1 bestaat nu
        Recipe.objects.filter(pk=self.brood.pk).update(final_weight=Decimal("600"))
        RecipeIngredient.objects.filter(recipe=self.brood, ingredient=self.water).update(
            is_weekwater=True
        )

        proef = maak_proef(self.brood, "meer water")
        neem_in_gebruik(proef)

        self.brood.refresh_from_db()
        self.assertEqual(self.brood.final_weight, Decimal("600.00"))
        self.assertTrue(self.brood.recipe_ingredients.get(ingredient=self.water).is_weekwater)
        buiten = RecipeVersion.objects.get(recipe=self.brood, naam=NAAM_BUITEN_HET_SCHERM)
        self.assertIn("is_weekwater", [w["veld"] for w in buiten.wijzigingen])

    def test_oude_proef_na_live_wijziging_waarschuwt(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        self.assertTrue(gevolgen_van(proef)["basis_is_huidig"])
        # R16g: het stuksgewicht alleen is geen andere stand; het aantal wel.
        Recipe.objects.filter(pk=self.brood.pk).update(default_quantity=12)
        self.assertFalse(gevolgen_van(proef)["basis_is_huidig"])

    # 2. Batchrecept: stuksgewicht met het verlies van de proef
    def test_batch_stuksgewicht_volgt_het_verlies_van_de_proef(self) -> None:
        Recipe.objects.filter(pk=self.brood.pk).update(batch_invoer=True)
        proef = maak_proef(self.brood, "minder verlies")
        bewaar_proef(proef, self._structuur(), {"production_loss": Decimal("5")})
        # R16g: de snapshot draagt geen stuk; het volgt uit de batch met het verlies van de proef.
        self.assertNotIn("final_weight", proef.snapshot["recept"])
        voor = Recipe.objects.get(pk=self.brood.pk).final_weight

        neem_in_gebruik(proef)

        self.brood.refresh_from_db()
        factor = verliesfactor(*resolve_recipe_loss(self.brood))
        verwacht = stuksgewicht_uit(Decimal(self.brood.batch_g or 0), factor, 10)
        self.assertEqual(self.brood.final_weight, verwacht)
        self.assertNotEqual(self.brood.final_weight, voor)
        self.assertEqual(self.brood.production_loss, Decimal("5"))

    # 3. Allergeenmelding zonder stuksgewicht
    def test_allergeen_in_subrecept_zonder_stuksgewicht(self) -> None:
        sesam = Ingredient.objects.create(
            tenant=self.tenant, name="V-sesam", category="zaden", allergens=["sesame"]
        )
        RecipeIngredient.objects.create(
            recipe=self.desem, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        proef = maak_proef(self.desem, "met sesam")
        proef.snapshot["regels"].append(
            {
                "ingredient_id": sesam.pk,
                "naam": "V-sesam",
                "percentage": "5",
                "amount_grams": None,
                "input_mode": "pct",
                "is_flour": False,
                "is_weekwater": False,
                "display_order": 1,
            }
        )
        proef.save()

        self.assertEqual(gevolgen_van(proef)["allergenen_erbij"], ["sesame"])

    # 4. Status opnieuw na de lock
    def test_dubbele_klik_en_weggooien_na_in_gebruik_weigeren(self) -> None:
        proef = maak_proef(self.brood, "a")
        oud = RecipeVersion.objects.get(pk=proef.pk)
        neem_in_gebruik(proef)
        with self.assertRaises(ValidationError):
            neem_in_gebruik(oud)
        with self.assertRaises(ValidationError):
            gooi_proef_weg(oud)
        self.assertEqual(
            RecipeVersion.objects.get(pk=proef.pk).status, RecipeVersionStatus.IN_GEBRUIK
        )

    # 5. Proefopslag bouwt op de proef
    def test_opslaan_zonder_productie_houdt_het_gewicht_van_de_proef(self) -> None:
        proef = maak_proef(self.brood, "zwaarder")
        bewaar_proef(proef, self._structuur(), {"batch_g": Decimal("7000")})
        bewaar_proef(proef, self._structuur("72"))
        # R16e: de proef houdt de getypte batch; het stuk volgt eruit.
        self.assertEqual(Decimal(proef.snapshot["recept"]["batch_g"]), Decimal("7000"))

    def test_categorie_leegmaken_en_geen_nieuwe_categorie(self) -> None:
        cat = RecipeCategory.objects.create(tenant=self.tenant, name="V-brood-cat")
        Recipe.objects.filter(pk=self.brood.pk).update(category=cat)
        proef = maak_proef(self.brood, "zonder categorie")
        bewaar_proef(proef, self._structuur() | {"clear_category": True})
        self.assertIsNone(proef.snapshot["recept"]["category_id"])
        with self.assertRaises(ValidationError):
            bewaar_proef(proef, self._structuur() | {"category_name": "Bestaat niet"})

    # 6. Startversie alleen voor dit recept
    def test_eerste_proef_maakt_alleen_v1_van_dit_recept(self) -> None:
        maak_proef(self.brood, "a")
        self.assertFalse(RecipeVersion.objects.filter(recipe=self.desem).exists())

    def test_vergrendel_geeft_het_recept_vers_uit_de_database(self) -> None:
        from django.db import transaction

        from recipes.services.recept_proef import vergrendel

        Recipe.objects.filter(pk=self.brood.pk).update(final_weight=Decimal("600"))
        with transaction.atomic():
            self.assertEqual(vergrendel(self.brood).final_weight, Decimal("600.00"))

    # Tweede koude blik (26 nov 2026)
    def test_batch_volgt_een_gewijzigde_bakkerijstandaard(self) -> None:
        from recipes.services.batch_yield import herleid_batch_stuksgewichten

        Recipe.objects.filter(pk=self.brood.pk).update(batch_invoer=True, production_loss=None)
        self.tenant.default_production_loss = Decimal("15")
        self.tenant.save(update_fields=["default_production_loss"])
        herleid_batch_stuksgewichten(self.tenant, [self.brood.pk], actor=None)
        proef = maak_proef(self.brood, "ongewijzigd")
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss"])
        herleid_batch_stuksgewichten(self.tenant, [self.brood.pk], actor=None)
        self.brood.refresh_from_db()
        na_standaard = self.brood.final_weight
        self.assertNotIn("final_weight", proef.snapshot["recept"])  # R16g

        neem_in_gebruik(proef)

        self.brood.refresh_from_db()
        self.assertEqual(self.brood.final_weight, na_standaard)

    def test_in_gebruik_nemen_weigert_een_proef_die_na_het_tonen_is_opgeslagen(self) -> None:
        from recipes.services.recept_proef import ProefVerouderd

        proef = maak_proef(self.brood, "sesam later")
        gezien = gevolgen_van(proef)["bijgewerkt"]
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone
        from django.utils.dateparse import parse_datetime

        later = timezone.now() + timedelta(seconds=1)  # de klok staat vast: opslaan is later
        with patch("django.utils.timezone.now", return_value=later):
            bewaar_proef(proef, self._structuur("72"))

        with self.assertRaises(ProefVerouderd):
            neem_in_gebruik(proef, geladen_bijgewerkt=parse_datetime(gezien))
        self.assertEqual(RecipeVersion.objects.get(pk=proef.pk).status, RecipeVersionStatus.PROEF)

    # Derde koude blik (B6, 26 nov 2026)
    def test_nacht_zet_een_botsende_planning_niet_live_en_meldt_het(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from alerts.models import Alert
        from recipes.services.recept_in_gebruik import activeer_geplande

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        morgen = timezone.localdate() + timedelta(days=1)
        proef = maak_proef(self.brood, "gepland")
        neem_in_gebruik(proef, morgen)
        Recipe.objects.filter(pk=self.brood.pk).update(default_quantity=12)

        uitkomst = activeer_geplande(vandaag=morgen)
        activeer_geplande(vandaag=morgen)  # tweede nacht: geen tweede melding

        self.assertEqual((uitkomst["in_gebruik"], uitkomst["botsing"]), (0, [proef.pk]))
        self.assertEqual(RecipeVersion.objects.get(pk=proef.pk).status, RecipeVersionStatus.GEPLAND)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.default_quantity, 12)
        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type="recipe_version_conflict").count(),
            1,
        )

    def test_nacht_toetst_onder_de_lock_of_de_versie_nog_voor_vandaag_staat(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from recipes.services.recept_in_gebruik import NietMeerGepland

        proef = maak_proef(self.brood, "verzet")
        neem_in_gebruik(proef, timezone.localdate() + timedelta(days=3))
        with self.assertRaises(NietMeerGepland):
            neem_in_gebruik(proef, door_planning=timezone.localdate())

    def test_te_laat_ingehaalde_versie_houdt_zijn_ingangsdatum(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        proef = maak_proef(self.brood, "laat")
        gisteren = timezone.localdate() - timedelta(days=1)
        neem_in_gebruik(proef, timezone.localdate() + timedelta(days=1))
        RecipeVersion.objects.filter(pk=proef.pk).update(ingangsdatum=gisteren)

        neem_in_gebruik(proef, door_planning=timezone.localdate())

        self.assertEqual(RecipeVersion.objects.get(pk=proef.pk).ingangsdatum, gisteren)
