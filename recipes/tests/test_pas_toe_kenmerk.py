"""Wat niets rekent, als wijziging (plan oude invoer weg, O1): weekwater, volgorde en de kop.

Tot nu toe deed het receptscherm dit via de oude invoer (die daarbij alle getallen opnieuw
rekende en terugschreef); nu gaat het als wijziging of kop naar de server en blijven de getallen
precies staan.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe import pas_toe
from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetIngredient, ZetVolgorde, ZetWeekwater
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.vormen import koppel, regels

D = Decimal


def _w(veld: str, sleutel: Any, waarde: Any, **extra: Any) -> dict[str, Any]:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": D(waarde), "eenheid": "", **extra}


class _Basis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Kenmerkbrood",
            rekenwijze="pct",
            batch_g=D("1670"),
            default_quantity=1,
            production_loss=D("0"),
            bake_loss=D("0"),
        )
        regels(
            self.recept,
            self.tenant,
            [("Tarwebloem", "100", None), ("Water", "65", None), ("Zout", "2", None, False)],
        )
        self.rij = {
            ri.ingredient.name: ri.pk
            for ri in self.recept.recipe_ingredients.select_related("ingredient")
        }

    def _getallen(self, recept: Recipe) -> list[tuple[str, str, str]]:
        return sorted(
            (ri.ingredient.name, str(ri.percentage), str(ri.amount_grams))
            for ri in recept.recipe_ingredients.select_related("ingredient")
        )

    def _sla_op(self, getypt: list[dict[str, Any]], kop: dict[str, Any] | None = None) -> Recipe:
        self.recept.refresh_from_db()
        return sla_getypt_op(
            self.recept, self.tenant, getypt, loaded_updated_at=self.recept.updated_at, kop=kop
        )


class KenmerkTakTests(_Basis):
    def _vorm(self) -> Any:
        from recipes.services.calc.pas_toe.productie import lees_vorm

        return lees_vorm(self.recept)

    def test_Weekwater(self) -> None:
        vorm = self._vorm()
        na = pas_toe(vorm, ZetWeekwater(self.rij["Water"], True))
        assert not isinstance(na, Geweigerd)
        water = next(r for r in na.regels if r.sleutel == self.rij["Water"])
        self.assertTrue(water.is_weekwater)
        self.assertEqual([r.getal for r in na.regels], [r.getal for r in vorm.regels])
        self.assertEqual(na.batch_g, vorm.batch_g)
        self.assertIsInstance(pas_toe(vorm, ZetWeekwater(999999, True)), Geweigerd)

    def test_Volgorde(self) -> None:
        vorm = self._vorm()
        na = pas_toe(vorm, ZetVolgorde(self.rij["Zout"], 0))
        assert not isinstance(na, Geweigerd)
        volgorde = [r.sleutel for r in sorted(na.regels, key=lambda r: r.volgorde)]
        self.assertEqual(volgorde, [self.rij["Zout"], self.rij["Tarwebloem"], self.rij["Water"]])
        self.assertEqual(
            {r.sleutel: r.getal for r in na.regels}, {r.sleutel: r.getal for r in vorm.regels}
        )

    def test_Ingredient(self) -> None:
        vorm = self._vorm()
        suiker = Ingredient.objects.create(tenant=self.tenant, name="Kenmerksuiker")
        na = pas_toe(vorm, ZetIngredient(self.rij["Zout"], suiker.pk, False))
        assert not isinstance(na, Geweigerd)
        zout = next(r for r in na.regels if r.sleutel == self.rij["Zout"])
        self.assertEqual((zout.ingredient_id, zout.getal), (suiker.pk, D("2")))
        self.assertEqual(na.batch_g, vorm.batch_g)
        self.assertIsInstance(pas_toe(vorm, ZetIngredient(999999, suiker.pk, False)), Geweigerd)


class KenmerkOpslagTests(_Basis):
    def test_wissel_houdt_het_getal_en_de_plek(self) -> None:
        suiker = Ingredient.objects.create(tenant=self.tenant, name="Kenmerksuiker")
        recept = self._sla_op(
            [
                {
                    "veld": "wissel",
                    "sleutel": str(self.rij["Zout"]),
                    "waarde": None,
                    "eenheid": "",
                    "ingredient": suiker.pk,
                }
            ]
        )
        # De schrijver koppelt rijen per ingrediënt: de regel krijgt een nieuwe rij op dezelfde plek.
        rij = recept.recipe_ingredients.get(display_order=2)
        self.assertEqual((rij.ingredient_id, rij.percentage), (suiker.pk, D("2")))
        self.assertEqual(recept.recipe_ingredients.count(), 3)

    def test_wissel_naar_meel_houdt_het_meel_op_100_en_de_grammen(self) -> None:
        """Koude blik 7f7b4953d, M3: Zout (2 %) wordt Speltmeel. Bewaard werd 102 % meel; het
        scherm toonde 98,04 / 63,73 / 1,96 en een getypte 65 % bleef 63,73 %."""
        spelt = Ingredient.objects.create(tenant=self.tenant, name="Kenmerkspelt", category="bloem")
        from recipes.services.rekenblad import rekenblad

        def grammen(r: Recipe) -> list[Any]:
            return [g["gram"] for g in rekenblad(r)["regels"][f"0/{r.pk}"]]

        self.recept.refresh_from_db()
        voor = grammen(self.recept)
        recept = self._sla_op(
            [
                {
                    "veld": "wissel",
                    "sleutel": str(self.rij["Zout"]),
                    "waarde": None,
                    "eenheid": "",
                    "ingredient": spelt.pk,
                }
            ]
        )
        meel = sum(
            (ri.percentage or D(0) for ri in recept.recipe_ingredients.filter(is_flour=True)),
            D(0),
        )
        self.assertEqual(meel, D("100"))
        pct = {
            ri.ingredient.name: ri.percentage
            for ri in recept.recipe_ingredients.select_related("ingredient")
        }
        self.assertEqual(pct["Water"], D("63.7255"))
        self.assertEqual(pct["Kenmerkspelt"], D("1.9608"))
        # De gewichten blijven: alleen de procenten volgen het nieuwe meel.
        recept.refresh_from_db()
        self.assertEqual(grammen(recept), voor)

    def test_wissel_van_het_enige_meel_naar_iets_anders_weigert(self) -> None:
        suiker = Ingredient.objects.create(tenant=self.tenant, name="Kenmerksuiker2")
        with self.assertRaises(ValidationError):
            self._sla_op(
                [
                    {
                        "veld": "wissel",
                        "sleutel": str(self.rij["Tarwebloem"]),
                        "waarde": None,
                        "eenheid": "",
                        "ingredient": suiker.pk,
                    }
                ]
            )

    def test_wissel_naar_een_ingredient_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="Vreemd")
        with self.assertRaises(ValidationError):
            self._sla_op(
                [
                    {
                        "veld": "wissel",
                        "sleutel": str(self.rij["Zout"]),
                        "waarde": None,
                        "eenheid": "",
                        "ingredient": vreemd.pk,
                    }
                ]
            )

    def test_weekwater_bewaart_de_vlag_en_geen_getal_verandert(self) -> None:
        voor = self._getallen(self.recept)
        recept = self._sla_op([_w("weekwater", self.rij["Water"], 1)])
        self.assertTrue(RecipeIngredient.objects.get(pk=self.rij["Water"]).is_weekwater)
        self.assertEqual(self._getallen(recept), voor)

    def test_volgorde_bewaart_de_plek_en_geen_getal_verandert(self) -> None:
        voor = self._getallen(self.recept)
        recept = self._sla_op([_w("volgorde", self.rij["Zout"], 0)])
        rijen = list(
            recept.recipe_ingredients.order_by("display_order").values_list("pk", flat=True)
        )
        self.assertEqual(rijen[0], self.rij["Zout"])
        self.assertEqual(self._getallen(recept), voor)

    def test_weekwater_in_een_eigen_subrecept(self) -> None:
        desem = Recipe.objects.create(
            tenant=self.tenant,
            name="Kenmerkdesem",
            rekenwijze="pct",
            batch_g=D("200"),
        )
        regels(desem, self.tenant, [("Roggemeel", "100", None), ("Water", "100", None)])
        koppel(self.recept, desem, pct="10")
        RecipeComposition.objects.filter(parent_recipe=self.recept).update(rekenwijze="pct")
        water = desem.recipe_ingredients.get(ingredient__name="Water")
        voor = staat(desem)
        self._sla_op([_w("weekwater", water.pk, 1, kind=desem.pk)])
        water.refresh_from_db()
        self.assertTrue(water.is_weekwater)
        na = staat(desem)
        self.assertEqual([r[2:4] for r in na["regels"]], [r[2:4] for r in voor["regels"]])
        # Een regel van een ander recept onder dit kind: ongeldig, niets bewaard.
        with self.assertRaises(ValidationError):
            self._sla_op([_w("weekwater", self.rij["Water"], 0, kind=desem.pk)])

    def test_voorbeeld_met_weekwater_heeft_dezelfde_grammen(self) -> None:
        from recipes.services.rekenblad import rekenblad

        voor = rekenblad(self.recept)["regels"]
        na = voorbeeld_getypt(self.recept, self.tenant, [_w("weekwater", self.rij["Water"], 1)])
        self.assertEqual(
            [r["gram"] for r in na["regels"][f"0/{self.recept.pk}"]],
            [r["gram"] for r in voor[f"0/{self.recept.pk}"]],
        )


class KopTests(_Basis):
    def test_kop_bewaart_naam_categorie_bereiding_voorraad_en_uitgang(self) -> None:
        categorie = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        voor = self._getallen(self.recept)
        recept = self._sla_op(
            [],
            {
                "naam": "Kenmerkbrood nieuw",
                "categorie": categorie.pk,
                "bereiding": [
                    {"instruction": "Kneden", "duration_minutes": 10, "temperature": None}
                ],
                "houd_voorraad": True,
                "uitgang": "verbruik",
            },
        )
        self.assertEqual(recept.name, "Kenmerkbrood nieuw")
        self.assertEqual(recept.category_id, categorie.pk)
        self.assertEqual(
            list(recept.preparation_steps.values_list("instruction", flat=True)), ["Kneden"]
        )
        self.assertTrue(recept.houd_voorraad)
        self.assertEqual(recept.uitgang, "verbruik")
        self.assertEqual(self._getallen(recept), voor)

    def test_kop_gelijk_aan_het_recept_schrijft_niets_g8(self) -> None:
        self.recept.refresh_from_db()
        bijgewerkt = self.recept.updated_at
        recept = self._sla_op([], {"naam": self.recept.name, "bereiding": []})
        self.assertEqual(recept.updated_at, bijgewerkt)

    def test_categorie_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = RecipeCategory.objects.create(tenant=self.other_tenant, name="Vreemd")
        with self.assertRaises(ValidationError):
            self._sla_op([], {"categorie": vreemd.pk})

    def test_naam_van_een_ander_recept_weigert_en_niets_blijft(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Bezet")
        with self.assertRaises(ValidationError):
            self._sla_op([_w("weekwater", self.rij["Water"], 1)], {"naam": "Bezet"})
        self.assertFalse(RecipeIngredient.objects.get(pk=self.rij["Water"]).is_weekwater)

    def test_kop_in_een_proef_raakt_live_niet(self) -> None:
        from recipes.services.recept_proef import bewaar_proef, maak_proef

        proef = maak_proef(self.recept, "Kopproef")
        bewaar_proef(
            proef,
            {},
            None,
            geladen_bijgewerkt=proef.bijgewerkt,
            getypt=[_w("weekwater", self.rij["Water"], 1)],
            kop={"bereiding": [{"instruction": "Proefstap"}]},
        )
        proef.refresh_from_db()
        self.assertEqual(
            [
                s["instruction"]
                for s in proef.snapshot.get("stappen")
                or proef.snapshot.get("preparation_steps")
                or []
            ],
            ["Proefstap"],
        )
        self.assertFalse(self.recept.preparation_steps.exists())
        self.assertFalse(RecipeIngredient.objects.get(pk=self.rij["Water"]).is_weekwater)
