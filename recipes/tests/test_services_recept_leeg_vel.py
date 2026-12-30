"""Regel "leeg vel" (besluit productowner 10 dec 2026, "1a"): een leeg recept neemt de lijst als
eindstand (``recept_leeg_vel.als_eindstand``), in welke volgorde de bakker ook klikte."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe
from recipes.services.calc.pas_toe.vorm import Vorm
from recipes.services.recept_getypt import sla_getypt_op
from recipes.services.recept_leeg_vel import als_eindstand
from recipes.services.rekenblad import rekenblad
from recipes.tests.test_pas_toe_leeg_vel import _vorm

D = Decimal


def _w(veld: str, sleutel: str, waarde: Any, eenheid: str, **extra: Any) -> dict[str, Any]:
    return {"veld": veld, "sleutel": sleutel, "waarde": waarde, "eenheid": eenheid, **extra}


class AlsEindstandTests(TwoTenantTestCase):
    def test_koppels_en_kindregels_eerst_dan_regels_in_gram_dan_productie(self) -> None:
        bloem = Ingredient.objects.create(tenant=self.tenant, name="LE-b", category="bloem")
        water = Ingredient.objects.create(tenant=self.tenant, name="LE-w")
        stappen: list[list[dict[str, Any]]] = []

        def toepassen(vorm: Vorm, lijst: list[dict[str, Any]], sleutels: dict[str, Any]) -> Vorm:
            stappen.append(lijst)
            return vorm

        leeg = _vorm(regels=(), koppels=(), batch_g=None)
        batch = _w("batch", "", 2000, "g")
        koppel = _w("nieuw_koppel", "nieuw-3", 0, "g", kind=9)
        kindregel = _w("nieuwe_kindregel", "nieuw-4", 200, "g", kind=9, ingredient=bloem.pk)
        als_eindstand(
            leeg,
            [
                batch,
                _w("nieuwe_regel", "nieuw-1", 65, "pct", ingredient=water.pk),
                koppel,
                kindregel,
                _w("nieuwe_regel", "nieuw-2", 1000, "g", ingredient=bloem.pk),
            ],
            {i.pk: i for i in (bloem, water)},
            toepassen,
        )
        self.assertEqual(stappen[0][:2], [koppel, kindregel])
        self.assertEqual(
            [(w["veld"], w["sleutel"], D(w["waarde"])) for w in stappen[0][2:]],
            [("nieuwe_regel", "nieuw-1", D("650")), ("nieuwe_regel", "nieuw-2", D("1000"))],
        )
        self.assertEqual(stappen[1], [batch])

    def test_regel_na_de_batch_gaat_in_klikvolgorde(self) -> None:
        """Koude blik f87a5ff34 M1 (1a): wat ná het eerste productieveld komt, gaat de gewone weg."""
        bloem = Ingredient.objects.create(tenant=self.tenant, name="LE-b", category="bloem")
        water = Ingredient.objects.create(tenant=self.tenant, name="LE-w")
        stappen: list[list[dict[str, Any]]] = []

        def toepassen(vorm: Vorm, lijst: list[dict[str, Any]], sleutels: dict[str, Any]) -> Vorm:
            stappen.append(lijst)
            return vorm

        per_batch, batch = _w("per_batch", "", 1, ""), _w("batch", "", 2000, "g")
        water_na = _w("nieuwe_regel", "nieuw-2", 650, "g", ingredient=water.pk)
        als_eindstand(
            _vorm(regels=(), koppels=(), batch_g=None),
            [
                _w("nieuwe_regel", "nieuw-1", 1000, "g", ingredient=bloem.pk),
                per_batch,
                batch,
                water_na,
            ],
            {i.pk: i for i in (bloem, water)},
            toepassen,
        )
        self.assertEqual([w["sleutel"] for w in stappen[0]], ["nieuw-1"])
        self.assertEqual(stappen[1], [per_batch, batch, water_na])


class LeegVelEindstandTests(TwoTenantTestCase):
    """Dezelfde eindstand, in welke volgorde de bakker ook klikte."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="LE-bloem", category="bloem"
        )
        self.water = Ingredient.objects.create(tenant=self.tenant, name="LE-water")
        self.melk = Ingredient.objects.create(tenant=self.tenant, name="LE-melk")

    def _op(self, lijst: list[dict[str, Any]]) -> tuple[Recipe, dict[str, D]]:
        recept = Recipe.objects.create(tenant=self.tenant, name=f"LE-{len(lijst)}-{id(lijst)}")
        recept = sla_getypt_op(recept, self.tenant, lijst, loaded_updated_at=recept.updated_at)
        blad = rekenblad(recept)
        gram = {
            r["naam"]: D(str(r["gram"])).quantize(D("0.01"))
            for r in blad["regels"][f"0/{recept.pk}"]
        }
        return recept, gram

    def test_water_in_procent_voor_het_meel_volgt_het_meel(self) -> None:
        recept, gram = self._op(
            [
                _w("nieuwe_regel", "nieuw-1", 65, "pct", ingredient=self.water.pk),
                _w("nieuwe_regel", "nieuw-2", 1000, "g", ingredient=self.bloem.pk),
            ]
        )
        self.assertEqual(gram, {"LE-water": D("650"), "LE-bloem": D("1000")})
        self.assertEqual((recept.rekenwijze, recept.batch_g), ("pct", D("1650")))

    def test_laatste_getal_wissel_weg_en_volgorde(self) -> None:
        recept, gram = self._op(
            [
                _w("nieuwe_regel", "nieuw-1", 1000, "g", ingredient=self.bloem.pk),
                _w("nieuwe_regel", "nieuw-2", 60, "pct", ingredient=self.water.pk),
                _w("regel", "nieuw-2", 70, "pct"),
                _w("wissel", "nieuw-2", None, "", ingredient=self.melk.pk),
                _w("nieuwe_regel", "nieuw-3", 5, "g", ingredient=self.water.pk),
                _w("verwijder_regel", "nieuw-3", None, ""),
                _w("volgorde", "nieuw-2", 0, ""),
                _w("weekwater", "nieuw-2", 1, ""),
            ]
        )
        self.assertEqual(gram, {"LE-melk": D("700"), "LE-bloem": D("1000")})
        regels = list(recept.recipe_ingredients.order_by("display_order"))
        self.assertEqual([r.ingredient_id for r in regels], [self.melk.pk, self.bloem.pk])
        self.assertTrue(regels[0].is_weekwater)

    def test_bloem_in_procent_eerst_weegt_0_g_tot_er_meel_in_gram_is(self) -> None:
        _, gram = self._op(
            [
                _w("nieuwe_regel", "nieuw-1", 100, "pct", ingredient=self.bloem.pk),
                _w("nieuwe_regel", "nieuw-2", 650, "g", ingredient=self.water.pk),
            ]
        )
        self.assertEqual(gram, {"LE-bloem": D("0"), "LE-water": D("650")})
