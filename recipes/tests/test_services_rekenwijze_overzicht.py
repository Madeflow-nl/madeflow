"""Overzicht, bijwerken en herstel van de rekenwijze, en het commando (ADR-0027)."""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.rekenwijze_overzicht import herstel, herstelvoorstel, overzicht, werk_bij
from recipes.tests.harnas.hulp import productie, staat
from recipes.tests.harnas.vormen import bouw_vormen


class RekenwijzeOverzichtTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def test_overzicht_telt_en_noemt_de_reden(self) -> None:
        werk_bij(self.tenant)
        stand = overzicht(self.tenant)
        self.assertGreater(stand.pct, 10)
        self.assertGreater(stand.gram, 3)
        self.assertEqual(stand.verouderd, ())
        redenen = {z.naam: z.reden for z in stand.zonder}
        self.assertIn("koppeling zonder percentage", redenen["V11 voordeeg gram hoofd"])
        self.assertIn("eigen regel zonder percentage", redenen["V33 variant eigen gram"])

    def test_zonder_bijwerken_meldt_het_overzicht_wat_achterloopt(self) -> None:
        stand = overzicht(self.tenant)
        self.assertIn("V01 procenten", stand.verouderd)
        self.assertEqual(werk_bij(self.tenant), Recipe.objects.filter(tenant=self.tenant).count())
        self.assertEqual(overzicht(self.tenant).verouderd, ())

    def test_voorstel_bewaart_niets(self) -> None:
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        voor = staat(recept)
        voorstel = herstelvoorstel(recept)
        self.assertEqual(staat(recept), voor)
        self.assertEqual(voorstel.rekenwijze_na, "pct")
        self.assertTrue(voorstel.verschillen)  # het vaste koppel gaat meeschalen

    def test_herstel_zet_het_recept_om(self) -> None:
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        voorstel = herstel(recept, self.user)
        recept.refresh_from_db()
        self.assertTrue(voorstel.lost_op)
        self.assertEqual(recept.rekenwijze, "pct")
        koppel = RecipeComposition.objects.get(parent_recipe=recept)
        self.assertEqual(koppel.rekenwijze, "pct")
        self.assertIsNotNone(koppel.percentage)

    def test_herstel_zonder_gevolg_voor_een_regel_die_alleen_percentages_mist(self) -> None:
        recept = self.vormen["03_gram_zonder_pct"]
        leg_rekenwijze_vast(recept)
        weegt = productie(recept)
        herstel(recept, self.user)
        self.assertEqual(productie(recept), weegt)

    def test_commando_droogloop_schrijft_niets(self) -> None:
        voor = {naam: staat(r) for naam, r in self.vormen.items()}
        uit = StringIO()
        with CaptureQueriesContext(connection) as ctx:
            call_command("recept_rekenwijze", tenant=self.tenant.slug, stdout=uit)
        schrijvend = [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "SAVEPOINT"))
        ]
        self.assertEqual(schrijvend, [])
        self.assertEqual({naam: staat(r) for naam, r in self.vormen.items()}, voor)
        tekst = uit.getvalue()
        self.assertIn("zonder rekenwijze", tekst)
        self.assertIn("V11 voordeeg gram hoofd", tekst)
        self.assertNotIn("na opnieuw opslaan", tekst)

    def test_commando_voorstel_laat_niets_achter(self) -> None:
        from core.models import ActivityLog

        voor = {naam: staat(r) for naam, r in self.vormen.items()}
        logregels = ActivityLog.objects.count()
        uit = StringIO()
        call_command("recept_rekenwijze", tenant=self.tenant.slug, voorstel=True, stdout=uit)
        self.assertEqual({naam: staat(r) for naam, r in self.vormen.items()}, voor)
        self.assertEqual(ActivityLog.objects.count(), logregels)
        self.assertIn("na opnieuw opslaan: pct", uit.getvalue())

    def test_commando_herstel_alleen_per_recept_van_deze_bakkerij(self) -> None:
        with self.assertRaises(CommandError):
            call_command("recept_rekenwijze", tenant=self.tenant.slug, herstel=True)
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd recept")
        with self.assertRaises(CommandError):
            call_command(
                "recept_rekenwijze", tenant=self.tenant.slug, herstel=True, recept=vreemd.pk
            )
        with self.assertRaises(CommandError):
            call_command("recept_rekenwijze", tenant="bestaat-niet")
