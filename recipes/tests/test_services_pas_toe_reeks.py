"""De meelcontrole geldt voor de eindstand van een reeks, niet voor een tussenstand (koude blik
9 dec 2026, ``pas_toe_reeks``).

Regressie: aanmaken in grammen met eerst een regel zonder meel (boter, water) en meel wisselen
(Tarwebloem weg, Speltbloem erbij) weigerden met "Een deeg met percentages heeft meel nodig.",
omdat elke tussenstap als eindstand getoetst werd; op main lukte het. Scherm (``maak_recept``,
``update_recipe_structure``), import (``create_recipe(getypte_batch=False)``) en de lijst
getypte wijzigingen (``recept_getypt``).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe
from recipes.services.calc.pas_toe import pas_toe_reeks
from recipes.services.calc.pas_toe.vorm import (
    MEEL_NODIG,
    Geweigerd,
    NieuweRegel,
    VerwijderRegel,
    Vorm,
)
from recipes.services.recept_aanmaken import maak_recept
from recipes.services.recept_getypt import vorm_na_getypt
from recipes.services.recipe_create import IngredientInput, create_recipe
from recipes.services.recipe_structure_update import update_recipe_structure

D = Decimal


def _regel(
    naam: str, i: int, *, pct: str | None = None, gram: str | None = None, meel: bool = False
) -> IngredientInput:
    return IngredientInput(
        ingredient_name=naam,
        percentage=D(pct) if pct else None,
        amount_grams=D(gram) if gram else None,
        input_mode="gram" if gram and not pct else "pct",
        is_flour=meel,
        display_order=i,
    )


def _rijen(recept: Recipe) -> list[tuple[str, Decimal | None]]:
    return list(
        recept.recipe_ingredients.order_by("display_order").values_list(
            "ingredient__name", "percentage"
        )
    )


class _Basis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ing = {
            naam: Ingredient.objects.get_or_create(
                tenant=self.tenant, name=naam, defaults={"category": cat}
            )[0]
            for naam, cat in (
                ("Tarwebloem", "bloem"),
                ("Speltbloem", "bloem"),
                ("Roomboter", "zuivel"),
                ("Suiker", "suiker"),
                ("Water", "vloeistof"),
            )
        }


class AanmakenInElkeVolgordeTests(_Basis):
    BOTER_EERST = (
        ("Roomboter", "250", False),
        ("Suiker", "250", False),
        ("Tarwebloem", "250", True),
    )

    def _gram(self, **kw: Any) -> Recipe:
        regels = [_regel(n, i, gram=g, meel=m) for i, (n, g, m) in enumerate(self.BOTER_EERST)]
        return create_recipe(tenant=self.tenant, ingredients=regels, default_quantity=10, **kw)

    def test_g1_gram_boter_eerst_als_meel_eerst(self) -> None:
        meel_eerst = create_recipe(
            tenant=self.tenant,
            name="Meel eerst",
            default_quantity=10,
            ingredients=[
                _regel(n, i, gram=g, meel=m)
                for i, (n, g, m) in enumerate(reversed(self.BOTER_EERST))
            ],
        )
        boter_eerst = self._gram(name="Boter eerst")
        self.assertEqual(boter_eerst.batch_g, meel_eerst.batch_g)
        self.assertEqual(boter_eerst.batch_g, D("750.00"))
        self.assertEqual({p for _, p in _rijen(boter_eerst)}, {D("100.0000")})

    def test_g1_import_boter_eerst(self) -> None:
        recept = self._gram(name="Import", getypte_batch=False, batch_g=D("750"))
        self.assertEqual(recept.batch_g, D("750.00"))
        self.assertEqual({p for _, p in _rijen(recept)}, {D("100.0000")})

    def test_g1_per_stuk_boter_eerst(self) -> None:
        self.assertEqual(self._gram(name="Per stuk", per_stuk=True).batch_g, D("750.00"))

    def test_g1_pct_water_eerst(self) -> None:
        recept = create_recipe(
            tenant=self.tenant,
            name="Pct water eerst",
            default_quantity=2,
            ingredients=[
                _regel("Water", 0, pct="65"),
                _regel("Tarwebloem", 1, pct="100", meel=True),
            ],
        )
        self.assertEqual(_rijen(recept), [("Water", D("65.0000")), ("Tarwebloem", D("100.0000"))])

    def test_g1_scherm_gram_water_eerst(self) -> None:
        recept = maak_recept(
            self.tenant,
            {
                "name": "Scherm water eerst",
                "default_quantity": 2,
                "batch_invoer": False,
                "ingredients": [
                    {
                        "ingredient_name": "Water",
                        "amount_grams": "650",
                        "input_mode": "gram",
                        "is_flour": False,
                        "display_order": 0,
                    },
                    {
                        "ingredient_name": "Tarwebloem",
                        "amount_grams": "1000",
                        "input_mode": "gram",
                        "is_flour": True,
                        "display_order": 1,
                    },
                ],
            },
        )
        self.assertEqual(recept.batch_g, D("1650.00"))
        self.assertEqual(_rijen(recept), [("Water", D("65.0000")), ("Tarwebloem", D("100.0000"))])


class MeelWisselenTests(_Basis):
    def setUp(self) -> None:
        super().setUp()
        self.recept = create_recipe(
            tenant=self.tenant,
            name="Wissel",
            default_quantity=2,
            ingredients=[
                _regel("Tarwebloem", 0, pct="100", gram="1000", meel=True),
                _regel("Water", 1, pct="65", gram="650"),
            ],
        )
        self.recept.refresh_from_db()

    def _wissel(self, regels: list[IngredientInput], stand: str) -> Recipe:
        recept = Recipe.objects.get(pk=self.recept.pk)
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name="Wissel",
            ingredient_inputs=regels,
            component_inputs=[],
            input_mode=stand,
            loaded_updated_at=recept.updated_at,
        )
        return Recipe.objects.get(pk=self.recept.pk)

    def test_v_meelregel_gram_wissel(self) -> None:
        recept = self._wissel(
            [_regel("Speltbloem", 0, gram="1000", meel=True), _regel("Water", 1, gram="650")],
            "gram",
        )
        self.assertEqual(recept.batch_g, D("1650.00"))
        self.assertEqual(
            [(n, round(p or 0, 3)) for n, p in _rijen(recept)],
            [("Speltbloem", D("100.000")), ("Water", D("65.000"))],
        )

    def test_v_meelregel_pct_wissel(self) -> None:
        recept = self._wissel(
            [_regel("Speltbloem", 0, pct="100", meel=True), _regel("Water", 1, pct="65")], "pct"
        )
        self.assertEqual(_rijen(recept), [("Speltbloem", D("100.0000")), ("Water", D("65.0000"))])
        # Meelwissel (VOOR_PO 12): al het meel vervangen met dezelfde meelbasis houdt de batch,
        # zoals op main (zonder de regel: G4 en dan G3, 1027,36 g).
        self.assertEqual(recept.batch_g, D("1650.00"))

    def test_meelwissel_pct_per_batch(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=True)
        recept = self._wissel(
            [_regel("Speltbloem", 0, pct="100", meel=True), _regel("Water", 1, pct="65")], "pct"
        )
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.batch_g, D("1650.00"))
        self.assertEqual(_rijen(recept), [("Speltbloem", D("100.0000")), ("Water", D("65.0000"))])

    def test_meelwissel_gram_per_batch(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(batch_invoer=True)
        recept = self._wissel(
            [_regel("Speltbloem", 0, gram="1000", meel=True), _regel("Water", 1, gram="650")],
            "gram",
        )
        self.assertEqual(recept.batch_g, D("1650.00"))

    def test_lijst_eerst_weg_dan_nieuw_meel(self) -> None:
        tarwe = self.recept.recipe_ingredients.get(ingredient__name="Tarwebloem")
        spelt = self.ing["Speltbloem"].pk
        uit = vorm_na_getypt(
            self.recept,
            [
                {
                    "veld": "verwijder_regel",
                    "sleutel": str(tarwe.pk),
                    "waarde": None,
                    "eenheid": "",
                },
                {
                    "veld": "nieuwe_regel",
                    "sleutel": "nieuw-1",
                    "waarde": D(1000),
                    "eenheid": "g",
                    "ingredient": spelt,
                },
                {"veld": "regel", "sleutel": "nieuw-1", "waarde": D(900), "eenheid": "g"},
            ],
        )
        grammen = {r.ingredient_id: r.getal for r in uit.vorm.regels}
        self.assertEqual(set(grammen), {spelt, self.ing["Water"].pk})
        self.assertEqual(uit.vorm.batch_g, D("1550.00"))

    def test_lijst_alleen_meel_weg_weigert(self) -> None:
        tarwe = self.recept.recipe_ingredients.get(ingredient__name="Tarwebloem")
        with self.assertRaisesMessage(ValidationError, MEEL_NODIG):
            vorm_na_getypt(
                self.recept,
                [
                    {
                        "veld": "verwijder_regel",
                        "sleutel": str(tarwe.pk),
                        "waarde": None,
                        "eenheid": "",
                    }
                ],
            )


class GedeeltelijkeMeelwijzigingTests(_Basis):
    """50/50 naar 70/30 in %: geen meelwissel, G4 zoals nu (de batch blijft, de grammen schuiven)."""

    def _recept(self, per_batch: bool) -> Recipe:
        recept = create_recipe(
            tenant=self.tenant,
            name=f"Half om half {per_batch}",
            default_quantity=2,
            ingredients=[
                _regel("Tarwebloem", 0, pct="50", gram="500", meel=True),
                _regel("Speltbloem", 1, pct="50", gram="500", meel=True),
                _regel("Water", 2, pct="65", gram="650"),
            ],
        )
        Recipe.objects.filter(pk=recept.pk).update(batch_invoer=per_batch)
        return Recipe.objects.get(pk=recept.pk)

    def _naar_70_30(self, recept: Recipe) -> Recipe:
        batch = recept.batch_g
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name=recept.name,
            ingredient_inputs=[
                _regel("Tarwebloem", 0, pct="70", meel=True),
                _regel("Speltbloem", 1, pct="30", meel=True),
                _regel("Water", 2, pct="65"),
            ],
            component_inputs=[],
            input_mode="pct",
            loaded_updated_at=recept.updated_at,
        )
        uit = Recipe.objects.get(pk=recept.pk)
        self.assertEqual(batch, D("1650.00"))
        self.assertEqual(uit.batch_g, batch)
        return uit

    def test_meelwissel_gedeeltelijk_per_stuk(self) -> None:
        uit = self._naar_70_30(self._recept(per_batch=False))
        self.assertEqual(
            _rijen(uit),
            [("Tarwebloem", D("70.0000")), ("Speltbloem", D("30.0000")), ("Water", D("65.0000"))],
        )

    def test_meelwissel_gedeeltelijk_per_batch(self) -> None:
        uit = self._naar_70_30(self._recept(per_batch=True))
        self.assertTrue(uit.batch_invoer)


class PasToeReeksTests(_Basis):
    def test_meelwissel_reeks(self) -> None:
        vorm = self._vorm()
        tarwe = NieuweRegel(self.ing["Tarwebloem"].pk, "gram", D(1000), True, False)
        water = NieuweRegel(self.ing["Water"].pk, "gram", D(650), False, False)
        uit = pas_toe_reeks(vorm, [tarwe, water])
        assert isinstance(uit, Vorm)
        spelt = NieuweRegel(self.ing["Speltbloem"].pk, "pct", D(100), True, False)
        wissel = pas_toe_reeks(uit, [VerwijderRegel(uit.regels[0].sleutel), spelt])
        assert isinstance(wissel, Vorm)
        self.assertEqual(wissel.batch_g, D("1650.00"))
        self.assertEqual(
            [(r.ingredient_id, r.getal) for r in wissel.regels],
            [(self.ing["Water"].pk, D("65.0000")), (self.ing["Speltbloem"].pk, D("100.0000"))],
        )
        # Een andere meelbasis (Speltbloem 80 % voor Tarwebloem 100 %) is geen wissel: G3.
        spelt_80 = replace(spelt, waarde=D(80))
        anders = pas_toe_reeks(uit, [VerwijderRegel(uit.regels[0].sleutel), spelt_80])
        assert isinstance(anders, Vorm)
        self.assertEqual(anders.batch_g, D("976.53"))

    def _vorm(self) -> Vorm:
        from recipes.services.calc.pas_toe.lezen import vorm_van

        recept = Recipe.objects.create(tenant=self.tenant, name="Leeg", rekenwijze="pct")
        return vorm_van(recept, rekenwijze="pct")

    def test_g1_reeks_wacht_op_meel_en_weigert_de_eindstand(self) -> None:
        vorm = self._vorm()
        boter = NieuweRegel(self.ing["Roomboter"].pk, "gram", D(250), False, False)
        meel = NieuweRegel(self.ing["Tarwebloem"].pk, "gram", D(250), True, False)
        uit = pas_toe_reeks(vorm, [boter, meel])
        assert isinstance(uit, Vorm)
        self.assertEqual(uit.batch_g, D("500.00"))
        weg = pas_toe_reeks(uit, [VerwijderRegel(uit.regels[0].sleutel)])
        self.assertEqual(weg, Geweigerd("V-meelregel", MEEL_NODIG))
        self.assertIsInstance(pas_toe_reeks(vorm, [boter]), Geweigerd)
