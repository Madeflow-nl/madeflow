"""Aanmaken van een recept via de vorm (COMMIT_R11a).

Een nieuw recept krijgt zijn regels en koppels via dezelfde structuuropslag als het scherm
(``pas_toe`` en ``schrijf_vorm``): per regel één getal (P1, een procentregel zonder gram), de
batch zoals getypt, en per batch bij een gramdeeg zonder stuk (tak ``ZetPerBatch``). Verzonnen
recepten.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Recipe
from recipes.services.calc.bereken import Standaardbatch, bereken
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    NewRecipeData,
    create_composed_recipe,
    create_recipe,
    create_recipe_with_components,
)

D0 = Decimal("0")


def _regel(
    naam: str, gram: str | None = None, pct: str | None = None, *, meel: bool = False, nr: int = 0
) -> IngredientInput:
    return IngredientInput(
        ingredient_name=naam,
        amount_grams=Decimal(gram) if gram else None,
        percentage=Decimal(pct) if pct else None,
        is_flour=meel,
        input_mode="gram" if gram else "pct",
        display_order=nr,
    )


def _gramdeeg() -> list[IngredientInput]:
    return [
        _regel("AV-bloem", "1000", meel=True),
        _regel("AV-water", "650", nr=1),
        _regel("AV-zout", "20", nr=2),
    ]


def _grammen(recept: Recipe) -> dict[str, Decimal]:
    uitkomst = bereken(recept, Standaardbatch())
    return {
        i.ingredient_name: i.grams.quantize(Decimal("0.01"))
        for c in uitkomst.components
        for i in c.ingredients
    }


class AanmakenViaDeVormTests(MadeFlowTestCase):
    def _maak(self, naam: str, regels: list[IngredientInput], **extra: Any) -> Recipe:
        return create_recipe(
            tenant=self.tenant,
            name=naam,
            ingredients=regels,
            production_loss=D0,
            bake_loss=D0,
            **extra,
        )

    def test_gramdeeg_zonder_stuk_wordt_per_batch_zoals_getypt(self) -> None:
        recept = self._maak("AV-gram", _gramdeeg(), default_quantity=10)
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.batch_g, Decimal("1670"))
        self.assertEqual(recept.final_weight, Decimal("167.00"))  # het stuk volgt uit de batch
        regels = list(recept.recipe_ingredients.order_by("display_order"))
        self.assertEqual([r.amount_grams for r in regels], [None, None, None])  # P1
        self.assertEqual(
            [r.percentage for r in regels], [Decimal("100"), Decimal("65"), Decimal("2")]
        )
        self.assertEqual([r.input_mode for r in regels], ["gram", "gram", "gram"])
        # Wat de bakker typte komt terug uit de ene rekenweg.
        grammen = _grammen(recept)
        self.assertEqual(grammen["AV-bloem"], Decimal("1000.00"))
        self.assertEqual(grammen["AV-water"], Decimal("650.00"))

    def test_met_een_stuk_is_de_batch_aantal_maal_stuk(self) -> None:
        recept = self._maak("AV-stuk", _gramdeeg(), default_quantity=4, final_weight=Decimal("500"))
        self.assertFalse(recept.batch_invoer)
        self.assertEqual(recept.final_weight, Decimal("500.00"))
        self.assertEqual(recept.batch_g, Decimal("2000"))
        self.assertEqual(
            recept.recipe_ingredients.get(ingredient__name="AV-water").percentage, Decimal("65")
        )

    def test_alleen_procenten_geeft_geen_batch_en_blijft_per_stuk(self) -> None:
        regels = [_regel("AV-pbloem", pct="100", meel=True), _regel("AV-pwater", pct="70", nr=1)]
        recept = self._maak("AV-pct", regels)
        self.assertFalse(recept.batch_invoer)
        self.assertIsNone(recept.recipe_ingredients.get(ingredient__name="AV-pwater").amount_grams)

    def test_samengesteld_met_nieuw_subrecept_in_twee_lagen(self) -> None:
        voordeeg = NewRecipeData(
            name="AV-poolish",
            ingredients=[_regel("AV-vbloem", "200", meel=True), _regel("AV-vwater", "200", nr=1)],
        )
        ouder = create_recipe_with_components(
            tenant=self.tenant,
            name="AV-brood",
            ingredients=_gramdeeg(),
            components=[
                ComponentInput(
                    role=ComponentRole.VOORBEREIDING,
                    amount_grams=Decimal("400"),
                    new_recipe_data=voordeeg,
                    display_order=3,
                )
            ],
            production_loss=D0,
            bake_loss=D0,
        )
        kind = Recipe.objects.get(tenant=self.tenant, name="AV-poolish")
        self.assertEqual(kind.batch_g, Decimal("400"))
        self.assertEqual(
            kind.recipe_ingredients.get(ingredient__name="AV-vwater").percentage, Decimal("100")
        )
        self.assertTrue(ouder.batch_invoer)
        self.assertEqual(ouder.batch_g, Decimal("2070"))
        self.assertEqual(_grammen(ouder)["AV-bloem"], Decimal("1000.00"))

    def test_alleen_gewogen_subrecepten_wordt_per_batch(self) -> None:
        koek = self._maak(
            "AV-koek",
            [_regel("AV-kbloem", "500", meel=True)],
            final_weight=Decimal("50"),
            default_quantity=10,
        )
        noot = self._maak(
            "AV-noot", [_regel("AV-nnoot", "300", meel=True)], final_weight=Decimal("300")
        )
        zakje = create_composed_recipe(
            tenant=self.tenant,
            name="AV-zakje",
            components=[
                ComponentInput(
                    role=ComponentRole.VOORBEREIDING,
                    child_recipe_id=koek.pk,
                    amount_grams=Decimal("1800"),
                    display_order=0,
                ),
                ComponentInput(
                    role=ComponentRole.VOORBEREIDING,
                    child_recipe_id=noot.pk,
                    amount_grams=Decimal("700"),
                    display_order=1,
                ),
            ],
            production_loss=D0,
            bake_loss=D0,
        )
        self.assertTrue(zakje.batch_invoer)
        self.assertEqual(zakje.final_weight, Decimal("2500.00"))

    def test_subrecept_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        ander = Tenant.objects.create(name="AV-ander", slug="av-ander")
        vreemd = Recipe.objects.create(tenant=ander, name="AV-vreemd")
        with self.assertRaises(Recipe.DoesNotExist):
            create_composed_recipe(
                tenant=self.tenant,
                name="AV-mix",
                components=[
                    ComponentInput(
                        role=ComponentRole.VOORBEREIDING,
                        child_recipe_id=vreemd.pk,
                        amount_grams=Decimal("100"),
                    )
                ],
            )
        self.assertFalse(Recipe.objects.filter(tenant=self.tenant, name="AV-mix").exists())

    def test_naam_bestaat_al_bij_een_nieuw_subrecept(self) -> None:
        self._maak("AV-dubbel", _gramdeeg())
        nieuw = NewRecipeData(name="AV-dubbel", ingredients=[_regel("AV-x", "100", meel=True)])
        with self.assertRaises(ValidationError):
            create_recipe_with_components(
                tenant=self.tenant,
                name="AV-ouder",
                ingredients=_gramdeeg(),
                components=[
                    ComponentInput(
                        role=ComponentRole.VOORBEREIDING,
                        amount_grams=Decimal("100"),
                        new_recipe_data=nieuw,
                    )
                ],
            )
