"""Een regel erbij of eraf in een subrecept, vanuit de ouder (plan oude invoer weg, O3a), en een
regel van een gedeeld subrecept in een proef. Tot nu toe deed het scherm dit via de oude invoer
(``modified_child_recipes``), die de grammen zelf terugrekende.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.services.rekenblad import rekenblad
from recipes.tests.test_services_pas_toe_koppelen import _Deeg
from recipes.tests.test_services_recept_getypt_kindregel import KindBasis, _regels, _w

D = Decimal


class KindregelErbijErafTests(KindBasis):
    def setUp(self) -> None:
        super().setUp()
        self._met_desembatch()
        self.rogge = Ingredient.objects.create(tenant=self.tenant, name="V-rogge", category="meel")
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout")

    def _sla_op(self, getypt: list[dict[str, Any]], **extra: Any) -> None:
        self.brood.refresh_from_db()
        sla_getypt_op(
            self.brood, self.tenant, getypt, loaded_updated_at=self.brood.updated_at, **extra
        )
        self.brood.refresh_from_db()

    def test_nieuwe_kindregel_in_gram_komt_terug_in_de_ouder(self) -> None:
        blad = rekenblad(self.brood)
        getypt = [
            _w(
                "nieuwe_kindregel",
                "nieuw-1",
                "10",
                "g",
                kind=self.desem.pk,
                ingredient=self.zout.pk,
            )
        ]
        voorbeeld = voorbeeld_getypt(self.brood, self.tenant, getypt)
        kind = _regels(voorbeeld, self.desem, self.brood.pk)
        self.assertAlmostEqual(kind["V-zout"]["gram"], 10, places=1)
        # De eigen regels van het brood blijven.
        self.assertAlmostEqual(
            _regels(voorbeeld, self.brood)["V-water"]["gram"],
            _regels(blad, self.brood)["V-water"]["gram"],
            delta=0.011,  # Tolerantie: 0,01 g per regel
        )
        self._sla_op(getypt)
        self.assertTrue(self.desem.recipe_ingredients.filter(ingredient=self.zout).exists())

        # Zelfde grammen; alleen de nieuwe regel heeft na opslaan een echte regel-id.
        def zonder_id(blad: dict[str, Any]) -> dict[str, Any]:
            return {k: [{**r, "regel_id": None} for r in v] for k, v in blad["regels"].items()}

        self.assertEqual(zonder_id(rekenblad(self.brood)), zonder_id(voorbeeld))

    def test_nieuwe_kindregel_daarna_typen_op_de_tijdelijke_sleutel(self) -> None:
        getypt = [
            _w(
                "nieuwe_kindregel",
                "nieuw-1",
                "10",
                "g",
                kind=self.desem.pk,
                ingredient=self.zout.pk,
            ),
            _w("kindregel", "nieuw-1", "20", "g", kind=self.desem.pk),
        ]
        kind = _regels(voorbeeld_getypt(self.brood, self.tenant, getypt), self.desem, self.brood.pk)
        self.assertAlmostEqual(kind["V-zout"]["gram"], 20, places=1)

    def test_weekwater_op_een_nieuwe_kindregel(self) -> None:
        """Koude blik 7f7b4953d, M4: weekwater aan op een nieuwe regel in het subrecept werd niet
        bewaard (de sleutel nieuw-1 kon niet met ``kind``)."""
        water = Ingredient.objects.create(tenant=self.tenant, name="V-weekwater")
        self._sla_op(
            [
                _w(
                    "nieuwe_kindregel",
                    "nieuw-1",
                    "30",
                    "g",
                    kind=self.desem.pk,
                    ingredient=water.pk,
                ),
                _w("weekwater", "nieuw-1", 1, kind=self.desem.pk),
            ]
        )
        self.assertTrue(self.desem.recipe_ingredients.get(ingredient=water).is_weekwater)

    def test_verwijder_kindregel(self) -> None:
        getypt = [_w("verwijder_kindregel", self.desemwater.pk, kind=self.desem.pk)]
        voorbeeld = voorbeeld_getypt(self.brood, self.tenant, getypt)
        self.assertNotIn("V-water", _regels(voorbeeld, self.desem, self.brood.pk))
        self._sla_op(getypt)
        self.assertFalse(RecipeIngredient.objects.filter(pk=self.desemwater.pk).exists())
        # Een regel van een ander recept onder dit kind: ongeldig.
        with self.assertRaises(ValidationError):
            self._sla_op([_w("verwijder_kindregel", self.waterregel.pk, kind=self.desem.pk)])

    def test_ingredient_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="V-vreemd")
        with self.assertRaises(ValidationError):
            voorbeeld_getypt(
                self.brood,
                self.tenant,
                [
                    _w(
                        "nieuwe_kindregel",
                        "nieuw-1",
                        "10",
                        "g",
                        kind=self.desem.pk,
                        ingredient=vreemd.pk,
                    )
                ],
            )

    def test_gedeeld_subrecept_kan_in_een_proef(self) -> None:
        from recipes.services.recept_proef import bewaar_proef, maak_proef

        ander = Recipe.objects.create(tenant=self.tenant, name="V-ander")
        RecipeComposition.objects.create(
            parent_recipe=ander,
            child_recipe=self.desem,
            role="voorbereiding",
            amount_grams=D("100"),
        )
        getypt = [_w("kindregel", self.desemwater.pk, "80", "pct", kind=self.desem.pk)]
        with self.assertRaises(ValidationError):
            self._sla_op(getypt)  # live: gedeeld weigert
        proef = maak_proef(self.brood, "Desem 80")
        bewaar_proef(
            proef,
            {},
            None,
            geladen_bijgewerkt=proef.bijgewerkt,
            getypt=getypt,
            subrecept_keuzes={self.desem.pk: "eigen"},
        )
        self.desemwater.refresh_from_db()
        self.assertEqual(self.desemwater.percentage, D("100"))  # live blijft
        from recipes.services.recept_subrecept import actieve_kindproeven

        kindproeven = actieve_kindproeven(proef)
        self.assertEqual([k.recipe_id for k in kindproeven], [self.desem.pk])
        water = next(
            r for r in kindproeven[0].snapshot["regels"] if r["ingredient_id"] == self.water.pk
        )
        self.assertEqual(D(str(water["percentage"])), D("80"))


class NieuwSubreceptMetRegelsTests(_Deeg):
    """Bakkersproef 10 dec 2026 (3): een nieuw subrecept (leeg aangemaakt door de kiezer) koppelen
    en er meteen regels in typen gaf "Ongeldige invoer" (400) en Opslaan bleef grijs; in een
    variant en in een gewoon recept."""

    def _leeg_subrecept(self, naam: str) -> Recipe:
        from recipes.services.recipe_create import create_recipe

        return create_recipe(tenant=self.tenant, name=naam, ingredients=[])

    def test_koppelen_en_regels_typen_in_een_variant_en_een_gewoon_recept(self) -> None:
        from recipes.services.variant_maken import maak_variant

        variant = maak_variant(self.wit, self.tenant)
        for recept in (variant, self.krent):
            with self.subTest(recept=recept.name):
                kind = self._leeg_subrecept(f"Vulling {recept.pk}")
                getypt = [
                    _w("nieuw_koppel", "nieuw-1", "150", "g", kind=kind.pk),
                    _w(
                        "nieuwe_kindregel",
                        "nieuw-2",
                        "100",
                        "g",
                        kind=kind.pk,
                        ingredient=self.rozijn.pk,
                    ),
                ]
                voorbeeld = voorbeeld_getypt(recept, self.tenant, getypt)
                self.assertEqual(_regels(voorbeeld, kind, recept.pk)["V-rozijn"]["gram"], 100.0)
                recept.refresh_from_db()
                sla_getypt_op(recept, self.tenant, getypt, loaded_updated_at=recept.updated_at)
                regel = RecipeIngredient.objects.get(recipe=kind)
                self.assertEqual(
                    (regel.ingredient_id, regel.amount_grams), (self.rozijn.pk, D("100"))
                )
                # Het koppel weegt wat het subrecept weegt (leeg vel voor het subrecept).
                koppel = RecipeComposition.objects.get(parent_recipe=recept, child_recipe=kind)
                kind.refresh_from_db()
                self.assertEqual(kind.batch_g, D("100"))
                self.assertIsNotNone(koppel.percentage or koppel.amount_grams)
