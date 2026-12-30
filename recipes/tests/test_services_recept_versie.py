"""Tests voor de snapshot en vergelijking van receptversies (ADR-0023, COMMIT_B2)."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_versie import bouw_snapshot, vergelijk_snapshots


class VersieBasis(TwoTenantTestCase):
    """Opzet: brood (bloem, water, desem-koppeling, één stap); gedeeld door de versietests."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="V-bloem", category="meel")
        self.water = Ingredient.objects.create(tenant=self.tenant, name="V-water", category="vocht")
        self.desem = Recipe.objects.create(tenant=self.tenant, name="V-desem")
        self.brood = Recipe.objects.create(
            tenant=self.tenant,
            name="V-brood",
            final_weight=Decimal("650"),
            default_quantity=10,
            production_loss=Decimal("15"),
        )
        RecipeIngredient.objects.create(
            recipe=self.brood,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            amount_grams=Decimal("3800"),
            is_flour=True,
        )
        self.waterregel = RecipeIngredient.objects.create(
            recipe=self.brood,
            ingredient=self.water,
            percentage=Decimal("70"),
            amount_grams=Decimal("2660"),
            display_order=1,
        )
        # Zoals een koppeling na één opslag staat: gewicht plus het door de server afgeleide %
        # (939 / 3800 meel). Alleen een gewicht zonder % komt in productie niet voor.
        RecipeComposition.objects.create(
            parent_recipe=self.brood,
            child_recipe=self.desem,
            role="voorbereiding",
            amount_grams=Decimal("939"),
            percentage=Decimal("24.71"),
        )
        PreparationStep.objects.create(recipe=self.brood, instruction="Kneden", duration_minutes=10)
        # Zoals na migratie 0051 (R3): de batch is wat het scherm toont.
        from recipes.services.calc.batch_vullen import vul_batch_g

        vul_batch_g(self.brood)
        self.brood.refresh_from_db()


class SnapshotTests(VersieBasis):
    def test_snapshot_bevat_recept_regels_koppelingen_en_stappen(self) -> None:
        s = bouw_snapshot(self.brood)

        self.assertEqual(s["formaat"], 1)
        # R16g: het stuksgewicht van het recept zit niet meer in een nieuwe snapshot, de batch wel.
        self.assertNotIn("final_weight", s["recept"])
        self.assertIn("batch_g", s["recept"])
        self.assertEqual(s["recept"]["default_quantity"], 10)
        self.assertEqual([r["naam"] for r in s["regels"]], ["V-bloem", "V-water"])
        self.assertEqual(s["regels"][1]["percentage"], "70.00")
        self.assertEqual(s["koppelingen"][0]["child_recipe_id"], self.desem.pk)
        self.assertEqual(s["koppelingen"][0]["amount_grams"], "939.00")
        self.assertEqual(s["stappen"][0]["instruction"], "Kneden")
        self.assertNotIn("regels", s["koppelingen"][0])  # inhoud van het subrecept zit er niet in

    def test_gelijke_snapshots_geven_geen_verschillen(self) -> None:
        self.assertEqual(
            vergelijk_snapshots(bouw_snapshot(self.brood), bouw_snapshot(self.brood)), []
        )

    def test_verschillen_per_regel_koppeling_en_recept(self) -> None:
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=Decimal("6500"))
        oud = bouw_snapshot(self.brood)
        self.waterregel.percentage = Decimal("72")
        self.waterregel.save()
        Recipe.objects.filter(pk=self.brood.pk).update(
            batch_g=Decimal("6566.10"), final_weight=Decimal("656.61")
        )
        RecipeComposition.objects.filter(parent_recipe=self.brood).delete()

        verschillen = vergelijk_snapshots(oud, bouw_snapshot(self.brood))

        self.assertIn(
            {
                "soort": "regel",
                "naam": "V-water",
                "veld": "maat",
                "oud": "70.00",
                "nieuw": "72.00",
                "eenheid": "%",
            },
            verschillen,
        )
        self.assertIn(
            {
                "soort": "koppeling",
                "naam": "V-desem",
                "veld": "aanwezig",
                "oud": "939.00",
                "nieuw": None,
                "eenheid": "g",
            },
            verschillen,
        )
        self.assertIn(
            {
                "soort": "recept",
                "naam": "",
                "veld": "batch_g",
                "oud": "6500.00",
                "nieuw": "6566.10",
                "eenheid": "",
            },
            verschillen,
        )
        self.assertNotIn("final_weight", {v["veld"] for v in verschillen})

    def test_stuksgewicht_alleen_geeft_geen_versie_G8(self) -> None:
        """R16g: een oude snapshot met het stuksgewicht en een nieuwe zonder zijn dezelfde stand,
        ook als het opgeslagen stuk afwijkt; de versielijst toont het niet."""
        from recipes.services.recept_versie import kern, zelfde_stand

        nieuw = bouw_snapshot(self.brood)
        oud = {**nieuw, "recept": {**nieuw["recept"], "final_weight": "612.34"}}

        self.assertEqual(kern(oud), kern(nieuw))
        self.assertTrue(zelfde_stand(oud, nieuw))
        self.assertEqual(vergelijk_snapshots(oud, nieuw), [])

    def test_batch_van_een_kant_leeg_staat_niet_in_de_lijst(self) -> None:
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=None)
        voor = bouw_snapshot(self.brood)
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=Decimal("6500"))

        self.assertEqual(vergelijk_snapshots(voor, bouw_snapshot(self.brood)), [])

    def test_versienummer_is_uniek_per_recept(self) -> None:
        RecipeVersion.objects.create(
            tenant=self.tenant, recipe=self.brood, nummer=1, status=RecipeVersionStatus.IN_GEBRUIK
        )
        RecipeVersion.objects.create(
            tenant=self.tenant, recipe=self.desem, nummer=1, status=RecipeVersionStatus.IN_GEBRUIK
        )
        with self.assertRaises(IntegrityError):
            RecipeVersion.objects.create(
                tenant=self.tenant, recipe=self.brood, nummer=1, status=RecipeVersionStatus.PROEF
            )

    def test_versies_zijn_per_bakkerij_gescoopt(self) -> None:
        RecipeVersion.objects.create(
            tenant=self.tenant, recipe=self.brood, nummer=1, status=RecipeVersionStatus.IN_GEBRUIK
        )
        self.assertEqual(RecipeVersion.objects.for_tenant(self.other_tenant).count(), 0)
        self.assertEqual(RecipeVersion.objects.for_tenant(self.tenant).count(), 1)

    def test_schakelaar_staat_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.receptversies_aan)


class HerstelTests(VersieBasis):
    """herstel_snapshot: snapshot -> live tabellen -> snapshot geeft hetzelfde (COMMIT_B3)."""

    def test_wijzigen_en_herstellen_geeft_exact_de_oude_snapshot(self) -> None:
        from recipes.services.recept_versie import herstel_snapshot

        voor = bouw_snapshot(self.brood)
        self.waterregel.percentage = Decimal("80")
        self.waterregel.save()
        self.brood.production_loss = None
        self.brood.final_weight = Decimal("700")
        self.brood.save()
        RecipeComposition.objects.filter(parent_recipe=self.brood).delete()

        herstel_snapshot(self.brood, voor)

        self.assertEqual(vergelijk_snapshots(voor, bouw_snapshot(self.brood)), [])

    def test_hernoemd_ingredient_wordt_niet_opnieuw_aangemaakt(self) -> None:
        from recipes.services.recept_versie import herstel_snapshot

        voor = bouw_snapshot(self.brood)
        self.water.name = "V-water nieuw"
        self.water.save()
        aantal = Ingredient.objects.filter(tenant=self.tenant).count()

        herstel_snapshot(self.brood, voor)

        self.assertEqual(Ingredient.objects.filter(tenant=self.tenant).count(), aantal)
        self.assertTrue(self.brood.recipe_ingredients.filter(ingredient=self.water).exists())

    def test_oude_snapshot_met_batchgewicht_laadt_en_negeert_het(self) -> None:
        """Snapshots van 4 en 5 dec 2026 dragen nog de sleutel van de kuip (besluit 1c, stap 9)."""
        from recipes.services.recept_versie import herstel_snapshot, kern

        voor = bouw_snapshot(self.brood)
        self.assertNotIn("batch_gewicht", voor["recept"])
        oud = {**voor, "recept": {**voor["recept"], "batch_gewicht": "50000.00"}}
        self.assertEqual(kern(oud), kern(voor))
        self.assertEqual(vergelijk_snapshots(oud, voor), [])
        self.brood.final_weight = Decimal("700")
        self.brood.save()

        herstel_snapshot(self.brood, oud)

        self.assertEqual(vergelijk_snapshots(voor, bouw_snapshot(self.brood)), [])

    def test_batch_g_in_de_kern_behalve_als_een_kant_hem_mist(self) -> None:
        """R6g: batch_g is een veld van de vorm; een oude snapshot zonder batch_g is gelijk (G8)."""
        from recipes.services.recept_versie import herstel_snapshot, kern, zelfde_stand

        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=Decimal("7399.00"))
        self.brood.refresh_from_db()
        voor = bouw_snapshot(self.brood)
        self.assertEqual(voor["recept"]["batch_g"], "7399.00")
        oud = {**voor, "recept": {k: v for k, v in voor["recept"].items() if k != "batch_g"}}
        self.assertNotEqual(kern(oud), kern(voor))
        self.assertEqual(kern(oud), kern(voor, zonder={"batch_g"}))
        self.assertTrue(zelfde_stand(oud, voor))
        ander = {**voor, "recept": {**voor["recept"], "batch_g": "7000.00"}}
        self.assertFalse(zelfde_stand(ander, voor))
        self.assertEqual(vergelijk_snapshots(oud, voor), [])
        # Een oude snapshot zonder batch_g laat het live getal staan; een nieuwe zet het terug.
        herstel_snapshot(self.brood, oud)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.batch_g, Decimal("7399.00"))
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=Decimal("1"))
        herstel_snapshot(self.brood, voor)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.batch_g, Decimal("7399.00"))

    def test_onbekend_formaat_weigert(self) -> None:
        from recipes.services.recept_versie import herstel_snapshot

        with self.assertRaises(ValueError):
            herstel_snapshot(self.brood, {"formaat": 99})


class StartversieTests(VersieBasis):
    """maak_startversies en controleer_rondgang (COMMIT_B3)."""

    def test_startversie_is_idempotent_en_per_bakkerij(self) -> None:
        from recipes.services.recept_versie import maak_startversies

        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        self.assertGreaterEqual(maak_startversies(self.tenant), 2)  # brood, desem en seed-recepten
        self.assertEqual(maak_startversies(self.tenant), 0)
        v1 = RecipeVersion.objects.get(recipe=self.brood)
        self.assertEqual((v1.nummer, v1.status), (1, RecipeVersionStatus.IN_GEBRUIK))
        self.assertEqual(v1.snapshot, bouw_snapshot(self.brood))
        self.assertFalse(RecipeVersion.objects.filter(recipe=vreemd).exists())

    def test_rondgang_is_schoon_en_schrijft_niets(self) -> None:
        from recipes.services.recept_versie import controleer_rondgang

        voor = bouw_snapshot(self.brood)
        bijgewerkt = Recipe.objects.get(pk=self.brood.pk).updated_at

        self.assertEqual(controleer_rondgang(self.tenant, [self.brood.pk, self.desem.pk]), {})

        self.assertEqual(bouw_snapshot(self.brood), voor)
        self.assertEqual(Recipe.objects.get(pk=self.brood.pk).updated_at, bijgewerkt)

    def test_rondgang_zet_ook_een_deeg_terug_dat_de_invoercontrole_niet_haalt(self) -> None:
        """R6g: herstel past geen invoerregels toe (P4): een deeg met meel != 100% gaat terug
        zoals het was; de rondgang vindt dan niets (eerder: een fout van de structuuropslag)."""
        from recipes.services.recept_versie import controleer_rondgang

        RecipeIngredient.objects.filter(recipe=self.brood, ingredient=self.bloem).update(
            percentage=Decimal("60")
        )
        self.brood.input_mode = "pct"
        self.brood.save(update_fields=["input_mode"])

        afwijkingen = controleer_rondgang(self.tenant, [self.brood.pk])

        self.assertEqual(afwijkingen, {})


class LiveVastleggenTests(FrozenTimeMixin, VersieBasis):
    """kern, huidige_versie en leg_live_vast (koude blik B1-B5)."""

    def test_kern_negeert_alleen_weergavenamen(self) -> None:
        from recipes.services.recept_versie import kern

        a = bouw_snapshot(self.brood)
        b = bouw_snapshot(self.brood)
        b["regels"][0]["naam"] = "andere naam"
        self.assertEqual(kern(a), kern(b))
        b["regels"][0]["is_weekwater"] = True
        self.assertNotEqual(kern(a), kern(b))

    def test_leg_live_vast_maakt_v1_en_daarna_alleen_bij_verschil_een_versie(self) -> None:
        from recipes.services.recept_versie import (
            NAAM_BUITEN_HET_SCHERM,
            huidige_versie,
            leg_live_vast,
        )

        self.assertIsNone(huidige_versie(self.brood))
        v1 = leg_live_vast(self.brood)
        self.assertEqual((v1.nummer, huidige_versie(self.brood)), (1, v1))
        self.assertEqual(leg_live_vast(self.brood), v1)

        Recipe.objects.filter(pk=self.brood.pk).update(final_weight=Decimal("600"))
        self.assertEqual(leg_live_vast(self.brood), v1)  # R16g: het stuk alleen is geen versie
        Recipe.objects.filter(pk=self.brood.pk).update(default_quantity=12)
        v2 = leg_live_vast(self.brood)

        v1.refresh_from_db()
        self.assertEqual((v2.nummer, v2.naam, v2.basis), (2, NAAM_BUITEN_HET_SCHERM, v1))
        self.assertEqual(v1.status, RecipeVersionStatus.EERDER)
        self.assertEqual(v2.snapshot["recept"]["default_quantity"], 12)

    def test_gepland_botst_met_live(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from recipes.services.recept_in_gebruik import neem_in_gebruik
        from recipes.services.recept_proef import maak_proef
        from recipes.services.recept_versie import gepland_botst_met_live

        proef = maak_proef(self.brood, "gepland")
        neem_in_gebruik(proef, timezone.localdate() + timedelta(days=2))
        proef.refresh_from_db()
        self.assertFalse(gepland_botst_met_live(proef))
        Recipe.objects.filter(pk=self.brood.pk).update(default_quantity=12)
        self.assertTrue(gepland_botst_met_live(proef))


class WeergaveVeldTests(VersieBasis):
    """Ruis in de versielijst (26 nov 2026)."""

    def test_invoermodus_van_het_recept_is_geen_wijziging_maar_blijft_bewaard(self) -> None:
        oud = bouw_snapshot(self.brood)
        Recipe.objects.filter(pk=self.brood.pk).update(input_mode="pct")
        nieuw = bouw_snapshot(self.brood)

        self.assertEqual(vergelijk_snapshots(oud, nieuw), [])
        self.assertNotEqual(oud["recept"]["input_mode"], nieuw["recept"]["input_mode"])

    def test_basisdeeg_koppeling_is_nooit_hoofddeeg(self) -> None:
        from recipes.services.recipe_create import ComponentInput, _create_composition

        anders = Recipe.objects.create(tenant=self.tenant, name="V-basis")
        comp = _create_composition(
            self.brood,
            anders,
            ComponentInput(
                child_recipe_id=anders.pk, role="basisdeeg", is_main_dough_ingredient=True
            ),
        )
        self.assertFalse(comp.is_main_dough_ingredient)

    def test_oude_hoofddeegvlag_op_basisdeeg_is_geen_wijziging(self) -> None:
        """Koude blik merge: oude koppelingen met de vlag aan gaven ruis bij de eerste proef."""
        from recipes.models import RecipeComposition
        from recipes.services.recept_versie import herstel_snapshot, kern

        anders = Recipe.objects.create(tenant=self.tenant, name="V-basis")
        comp = RecipeComposition.objects.create(
            parent_recipe=self.brood,
            child_recipe=anders,
            role="basisdeeg",
            is_main_dough_ingredient=True,
            percentage=Decimal("100"),
        )
        oud = bouw_snapshot(self.brood)
        oud["koppelingen"][-1]["is_main_dough_ingredient"] = True  # snapshot van voor de fix
        RecipeComposition.objects.filter(pk=comp.pk).update(is_main_dough_ingredient=False)
        nieuw = bouw_snapshot(self.brood)

        self.assertEqual(vergelijk_snapshots(oud, nieuw), [])
        self.assertEqual(kern(oud), kern(nieuw))
        # Herstel van zo'n oude snapshot loopt via structure-update en zet de vlag ook uit.
        herstel_snapshot(self.brood, oud)
        self.assertFalse(
            RecipeComposition.objects.get(
                parent_recipe=self.brood, role="basisdeeg"
            ).is_main_dough_ingredient
        )
