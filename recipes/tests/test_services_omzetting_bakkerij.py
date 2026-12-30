"""Omzetting per vorm voor een hele bakkerij (COMMIT_R7c): droogloop, schrijven, genest voordeeg.

Alleen verzonnen data: de harnasvormen en een seed-achtig brood met een genest voordeeg.
"""

from __future__ import annotations

from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze
from recipes.services.omzetting_bakkerij import SchermVerschuift, zet_bakkerij_om, zet_recepten_om
from recipes.services.omzetting_per_vorm import GRENS, scherm_per_regel
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen, koppel, regels
from recipes.tests.test_services_omzetting_per_vorm import gevallen, schaalt_mee

D = Decimal


def _seedbrood(t: Tenant) -> dict[str, Recipe]:
    """Een verzonnen brood in de vorm van de seeds: brood > voordeeg > desem, elk koppel leeg."""
    desem = Recipe.objects.create(tenant=t, name="Proef desem", input_mode="gram")
    regels(
        desem,
        t,
        [("Desemstart", "10", "6", False), ("Roggemeel", "100", "60"), ("Water", "100", "60")],
    )
    voordeeg = Recipe.objects.create(tenant=t, name="Proef voordeeg", input_mode="gram")
    regels(voordeeg, t, [("Speltmeel", "100", "700"), ("Water", "100", "700")])
    koppel(voordeeg, desem, hoofd=True)
    brood = Recipe.objects.create(
        tenant=t,
        name="Proef brood",
        input_mode="gram",
        final_weight=D("800"),
        default_quantity=1,
        production_loss=D("5"),
        bake_loss=D("10"),
    )
    regels(
        brood,
        t,
        [
            ("Speltbloem", "60", "3000"),
            ("Speltmeel", "40", "2000"),
            ("Water", "55", "2750"),
            ("Zout", "2.3", "115", False),
        ],
    )
    koppel(brood, voordeeg, hoofd=True, volgorde=0)
    zaden = Recipe.objects.create(tenant=t, name="Proef zaden", input_mode="gram")
    regels(zaden, t, [("Lijnzaad", None, "250", False), ("Water", None, "500", False)])
    koppel(brood, zaden, rol="afwerking", volgorde=1)
    return {"desem": desem, "voordeeg": voordeeg, "brood": brood}


class OmzettingBakkerijTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.v = bouw_vormen(self.tenant)
        self.gevallen = gevallen(self.v, bouw_k_vormen(self.tenant), bouw_internet(self.tenant))
        self.seed = _seedbrood(self.tenant)
        self.gevallen |= {n: ("1", self.seed[n]) for n in ("voordeeg", "brood")}

    def test_alles_samen_scherm_gelijk(self) -> None:
        voor = {n: scherm_per_regel(r) for n, (_, r) in self.gevallen.items()}
        uitkomsten = zet_recepten_om([r for _, r in self.gevallen.values()])
        self.assertTrue(all(u.omgezet for u in uitkomsten), [u.reden for u in uitkomsten])
        self.assertFalse([u.naam for u in uitkomsten if u.verschuift])
        for naam, (_, recept) in self.gevallen.items():
            with self.subTest(recept=naam):
                recept.refresh_from_db()
                self.assertTrue(afgeleide_rekenwijze(recept).eenduidig)
                na = scherm_per_regel(recept)
                for sleutel, gram in voor[naam].items():
                    if naam != "brood" or sleutel[0] in "-t":  # genest: zie hieronder
                        self.assertLessEqual(abs(na[sleutel] - gram), GRENS, sleutel)
                schaalt_mee(self, recept)

    def test_genest_voordeeg_schuift_alleen_binnen_de_tak(self) -> None:
        """Het brood houdt zijn regels en de tak; binnen de tak rekent het voordeeg zoals op zijn
        eigen scherm (productowner 9 dec, "a")."""
        brood, voordeeg = self.seed["brood"], self.seed["voordeeg"]
        uit = {u.recept_id: u for u in zet_recepten_om([brood, voordeeg])}
        self.assertLessEqual(uit[brood.pk].max_verschil_g, GRENS)
        self.assertGreater(uit[brood.pk].genest_g, GRENS)
        self.assertLessEqual(uit[voordeeg.pk].max_verschil_g, GRENS)

    def test_droogloop_schrijft_niets(self) -> None:
        recept = self.v["13_koppel_leeg_hoofd"]
        uitkomsten = zet_bakkerij_om(self.tenant)
        self.assertIn(recept.pk, {u.recept_id for u in uitkomsten if u.omgezet})
        self.assertEqual(Recipe.objects.get(pk=recept.pk).rekenwijze, "")
        self.assertFalse([u.naam for u in uitkomsten if u.verschuift])

    def test_schrijft_alles_behalve_vorm_7(self) -> None:
        zet_bakkerij_om(self.tenant, schrijf=True)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            with self.subTest(recept=recept.name):
                self.assertEqual(recept.rekenwijze == "", recept.name.startswith("V34"))

    def test_schrijven_geweigerd_als_het_scherm_verschuift(self) -> None:
        recept = self.v["13_koppel_leeg_hoofd"]
        with (
            mock.patch("recipes.services.omzetting_per_vorm.GRENS", D("-1")),
            self.assertRaises(SchermVerschuift),
        ):
            zet_bakkerij_om(self.tenant, schrijf=True)
        self.assertEqual(Recipe.objects.get(pk=recept.pk).rekenwijze, "")


class OmzettingRestpuntenTests(MadeFlowTestCase):
    """Koude blik dff5e9997, laag: lege recepten, niet te meten, wat blijft staan."""

    def test_leeg_recept_telt_alleen_de_eerste_keer(self) -> None:
        from core.models import ActivityLog

        leeg = Recipe.objects.create(tenant=self.tenant, name="Leeg proefrecept")
        eerste = {u.recept_id: u for u in zet_bakkerij_om(self.tenant, schrijf=True)}
        self.assertTrue(eerste[leeg.pk].omgezet)
        tweede = {u.recept_id: u for u in zet_bakkerij_om(self.tenant, schrijf=True)}
        self.assertFalse(tweede[leeg.pk].omgezet)
        self.assertFalse(tweede[leeg.pk].blijft_staan)
        self.assertEqual(
            ActivityLog.objects.filter(
                action="recipe_rekenwijze_omgezet", target_id=leeg.pk
            ).count(),
            1,
        )

    def test_scherm_na_de_omzetting_niet_te_rekenen_weigert_schrijven(self) -> None:
        recept = bouw_vormen(self.tenant)["13_koppel_leeg_hoofd"]
        echt = scherm_per_regel
        gemeten: set[int] = set()

        def tweede_keer_kapot(r: Recipe) -> dict[str, Decimal]:
            if r.pk == recept.pk and r.pk in gemeten:
                raise ValueError("kapot")
            gemeten.add(r.pk)
            return echt(r)

        with (
            mock.patch("recipes.services.omzetting_bakkerij.scherm_per_regel", tweede_keer_kapot),
            self.assertRaisesMessage(SchermVerschuift, "niet te meten"),
        ):
            zet_bakkerij_om(self.tenant, schrijf=True)
        self.assertEqual(Recipe.objects.get(pk=recept.pk).rekenwijze, "")

    def test_wat_niet_omgezet_wordt_blijft_staan(self) -> None:
        recepten = bouw_vormen(self.tenant)
        uit = {u.recept_id: u for u in zet_bakkerij_om(self.tenant)}
        vorm7 = next(r for n, r in recepten.items() if n.startswith("34"))
        self.assertTrue(uit[vorm7.pk].blijft_staan)
        self.assertFalse(uit[recepten["13_koppel_leeg_hoofd"].pk].blijft_staan)


class VoordeegZonderGetalSchermTests(TestCase):
    """Vorm 1b: het receptscherm vraagt om een percentage voor een voordeeg op 0 %."""

    def test_melding_op_het_receptscherm(self) -> None:
        tenant = Tenant.load()
        user = User.objects.create_user(username="r7c-bakker", password="r7c-wachtwoord")
        TenantStaff.objects.create(user=user, tenant=tenant, role=TenantStaff.ROLE_OWNER)
        poolish = Recipe.objects.create(tenant=tenant, name="R7c poolish")
        brood = Recipe.objects.create(tenant=tenant, name="R7c brood", rekenwijze="pct")
        RecipeComposition.objects.create(
            parent_recipe=brood, child_recipe=poolish, percentage=D("0"), rekenwijze="pct"
        )
        self.client.login(username="r7c-bakker", password="r7c-wachtwoord")
        url = reverse("recipes:recipe_detail", args=[brood.pk])
        pagina = self.client.get(url).content.decode()
        self.assertIn("Geef dit voordeeg een percentage", pagina)
        # Klikproef 9 dec 2026: niet klein, grijs en cursief, maar de gele band met uitleg.
        melding = pagina[
            pagina.index("Geef dit voordeeg") - 200 : pagina.index("Geef dit voordeeg")
        ]
        self.assertIn('class="rd-aanvullen"', melding)
        self.assertNotIn("rd-side-note", melding)
        self.assertIn("Het staat nu op 0 g en gaat niet mee in het deeg.", pagina)
        url = reverse("recipes:recipe_detail", args=[poolish.pk])
        self.assertNotContains(self.client.get(url), "Geef dit voordeeg een percentage")
