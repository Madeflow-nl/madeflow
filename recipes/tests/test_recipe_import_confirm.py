"""Tests voor de confirm-service (COMMIT_9): staging -> echte recepten.

Dekt: afhankelijkheidsvolgorde (child eerst) + is_active, nesting (2 niveaus),
circular-ref -> geweigerd (niets aangemaakt), naam-conflict nooit overschreven
(rest gaat door), bloem != 100% -> geblokkeerd via de create-service-vangnet,
tenant-isolatie, assertNumQueries-budget, en log_activity-aanroep. log_activity
wordt gemockt zodat de querytelling deterministisch blijft.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest import mock

from django.contrib.auth.models import User

from core.test_base import TwoTenantTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe
from recipes.models_import import RecipeImport
from recipes.services.calc.bereken import Batch, bereken
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)
from recipes.services.recipe_import.confirm import ConfirmError, confirm_import
from recipes.services.recipe_import.match import normalize_name

LOG = "recipes.services.recipe_import.confirm.log_activity"


def koppel_g(recept: Recipe, kind_id: int) -> Decimal:
    """Het gewicht van een voordeeg in zijn ouder zoals de motor het rekent op de bewaarde batch
    (R11b): een procentregel bewaart geen gram meer. Som van de kindregels onder deze ouder, met
    de geneste voordegen van het kind erbij. (De standaardbatch leest ``batch_g`` pas na R5.)"""
    assert recept.batch_g is not None
    uitkomst = bereken(recept, Batch(recept.batch_g))

    def som(ouder: int, kind: int) -> Decimal:
        totaal = Decimal("0")
        for comp in uitkomst.components:
            if comp.recipe_id == kind and comp.parent_recipe_id == ouder:
                totaal += sum((i.grams for i in comp.ingredients), Decimal("0"))
            elif comp.parent_recipe_id == kind:
                totaal += som(kind, comp.recipe_id)
        return totaal

    return som(recept.pk, kind_id).quantize(Decimal("0.01"))


def _ing(name: str, pct: float, *, is_flour: bool = False) -> dict[str, Any]:
    return {
        "ingredient_name": name,
        "percentage": pct,
        "amount_grams": None,
        "unit": None,
        "is_flour": is_flour,
        "source_text": f"{name} {pct}",
        "confidence": "hoog",
    }


def _ing_g(name: str, pct: float, grams: float, *, is_flour: bool = False) -> dict[str, Any]:
    """Ingredient met grammen (en de bron-% zoals de parse beide kan leveren)."""
    return {
        "ingredient_name": name,
        "percentage": pct,
        "amount_grams": grams,
        "unit": "g",
        "is_flour": is_flour,
        "source_text": f"{name} {grams}",
        "confidence": "hoog",
    }


def _recipe(
    name: str,
    ingredients: list[dict[str, Any]],
    *,
    links: list[str] | None = None,
    conflict: str | None = None,
    steps: list[str] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    node: dict[str, Any] = {
        "name": name,
        "total_pct": None,
        "confidence": "hoog",
        "source_cells": None,
        "ingredients": ingredients,
        "components": [{"child_name": child, "role": "voorbereiding"} for child in (links or [])],
        "preparation_steps": steps or [],
        "notes": notes,
        "sanity": None,
        "role": None,
    }
    if conflict:
        node["conflict_resolution"] = conflict
    return node


class ConfirmServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("conf_super", "c@x.nl", "pw123456")

    def _bestaand(self, naam: str, meel: str, gram: int) -> Recipe:
        """Een bestaand recept met één meelregel: een leeg kind weegt in de motor niets."""
        return create_recipe(
            tenant=self.tenant,
            name=naam,
            ingredients=[
                IngredientInput(
                    ingredient_name=meel,
                    amount_grams=Decimal(gram),
                    input_mode="gram",
                    is_flour=True,
                    display_order=0,
                )
            ],
        )

    def _import(self, raw: dict[str, Any], *, tenant: Any = None) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=tenant or self.tenant,
            source_filename="zaterdag.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    @mock.patch(LOG)
    def test_happy_child_eerst_recepten_actief(self, _log: mock.Mock) -> None:
        raw = {
            "components": [
                _recipe("Poolish", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)])
            ],
            "recipes": [
                _recipe(
                    "Brood A",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 60)],
                    links=["Poolish"],
                ),
                _recipe(
                    "Brood B",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 55)],
                    links=["Poolish"],
                ),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.created[0], "Poolish")  # child eerst
        self.assertEqual(set(result.created), {"Poolish", "Brood A", "Brood B"})
        for name in ("Poolish", "Brood A", "Brood B"):
            self.assertTrue(Recipe.objects.for_tenant(self.tenant).get(name=name).is_active)
        brood_a = Recipe.objects.for_tenant(self.tenant).get(name="Brood A")
        self.assertTrue(brood_a.components.filter(child_recipe__name="Poolish").exists())

    @mock.patch(LOG)
    def test_accept_one_pakt_alleen_eigen_subrecepten(self, _log: mock.Mock) -> None:
        # "Dit recept accepteren" mag ALLEEN het gekozen recept + z'n eigen voordegen maken,
        # niet de sub-recepten van de andere recepten in het bestand (de _select_nodes-bug).
        raw = {
            "components": [
                _recipe("Voordeeg A", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)]),
                _recipe("Soaker B", [_ing("Zaden", 50)]),
            ],
            "recipes": [
                _recipe(
                    "Brood A",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 60)],
                    links=["Voordeeg A"],
                ),
                _recipe(
                    "Brood B",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 55)],
                    links=["Soaker B"],
                ),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser, recipe_indices=[0])

        self.assertEqual(set(result.created), {"Brood A", "Voordeeg A"})
        scoped = Recipe.objects.for_tenant(self.tenant)
        self.assertFalse(scoped.filter(name="Brood B").exists())
        self.assertFalse(scoped.filter(name="Soaker B").exists())  # andermans sub-recept niet

    @mock.patch(LOG)
    def test_accept_one_pakt_grandchild_subrecept_transitief(self, _log: mock.Mock) -> None:
        # De keten volgen: Brood A -> Voordeeg A -> Desem A komt mee; Voordeeg B (van Brood B) niet.
        raw = {
            "components": [
                _recipe(
                    "Voordeeg A",
                    [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)],
                    links=["Desem A"],
                ),
                _recipe("Desem A", [_ing("Roggemeel", 100, is_flour=True), _ing("Water", 60)]),
                _recipe("Voordeeg B", [_ing("Bloem", 100, is_flour=True), _ing("Water", 55)]),
            ],
            "recipes": [
                _recipe(
                    "Brood A",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 60)],
                    links=["Voordeeg A"],
                ),
                _recipe(
                    "Brood B",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 55)],
                    links=["Voordeeg B"],
                ),
            ],
        }
        confirm_import(self._import(raw), actor=self.superuser, recipe_indices=[0])

        scoped = Recipe.objects.for_tenant(self.tenant)
        self.assertTrue(scoped.filter(name="Brood A").exists())
        self.assertTrue(scoped.filter(name="Voordeeg A").exists())
        self.assertTrue(scoped.filter(name="Desem A").exists())  # grandchild via de keten mee
        self.assertTrue(
            scoped.get(name="Voordeeg A").components.filter(child_recipe__name="Desem A").exists()
        )
        self.assertFalse(scoped.filter(name="Voordeeg B").exists())  # andermans voordeeg niet
        self.assertFalse(scoped.filter(name="Brood B").exists())

    @mock.patch(LOG)
    def test_nesting_twee_niveaus(self, _log: mock.Mock) -> None:
        raw = {
            "components": [
                _recipe("Levain", [_ing("Bloem", 100, is_flour=True), _ing("Water", 50)]),
                _recipe("Rogge Levain", [_ing("Water", 50)], links=["Levain"]),
            ],
            "recipes": [
                _recipe(
                    "Rogge",
                    [
                        _ing("Rogge bloem", 50, is_flour=True),
                        _ing("Rogge meel", 50, is_flour=True),
                        _ing("Water", 40),
                    ],
                    links=["Rogge Levain"],
                ),
            ],
        }
        confirm_import(self._import(raw), actor=self.superuser)

        rogge = Recipe.objects.for_tenant(self.tenant).get(name="Rogge")
        rogge_levain = Recipe.objects.for_tenant(self.tenant).get(name="Rogge Levain")
        self.assertTrue(rogge.components.filter(child_recipe__name="Rogge Levain").exists())
        self.assertTrue(rogge_levain.components.filter(child_recipe__name="Levain").exists())

    @mock.patch(LOG)
    def test_geweigerd_subrecept_blokkeert_ook_de_ouder(self, _log: mock.Mock) -> None:
        """Een subrecept zonder meel in procenten (glazuur) weigert (productowner 9 dec "2a"). Het brood
        dat ernaar verwijst komt er dan niet half bij (zonder glazuur), maar blokkeert met reden.
        Een subrecept zonder getal laat de import nog door (vangnet tot R15/R7c, "1a")."""
        raw = {
            "components": [_recipe("Glazuur", [_ing("Suiker", 60), _ing("Water", 40)])],
            "recipes": [
                _recipe(
                    "Zoet brood",
                    [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)],
                    links=["Glazuur"],
                ),
            ],
        }
        uit = confirm_import(self._import(raw), actor=self.superuser)
        scoped = Recipe.objects.for_tenant(self.tenant)
        self.assertFalse(scoped.filter(name__in=["Glazuur", "Zoet brood"]).exists())
        redenen = {b["name"]: b["reason"] for b in uit.blocked}
        self.assertIn("Zet een meelregel in het recept", redenen["Glazuur"])
        self.assertEqual(redenen["Zoet brood"], "subrecept Glazuur kon niet worden aangemaakt")

    @mock.patch(LOG)
    def test_bevestigen_bewaart_alleen_het_percentage_en_de_getypte_batch(
        self, _log: mock.Mock
    ) -> None:
        # R11b: bevestigen schrijft via de vorm; per regel één getal, de batch zoals getypt.
        raw = {
            "components": [],
            "recipes": [
                _recipe(
                    "Grambrood",
                    [_ing_g("Bloem", 100, 1000, is_flour=True), _ing_g("Water", 65, 650)],
                )
            ],
        }
        confirm_import(self._import(raw), actor=self.superuser)
        brood = Recipe.objects.for_tenant(self.tenant).get(name="Grambrood")
        self.assertEqual(brood.batch_g, Decimal("1650"))
        water = brood.recipe_ingredients.get(ingredient__name="Water")
        self.assertEqual(water.percentage, Decimal("65"))
        self.assertIsNone(water.amount_grams)

    @mock.patch(LOG)
    def test_voordeeg_component_krijgt_volledige_opbrengst(self, _log: mock.Mock) -> None:
        # Binnen een recept gaat het HELE voordeeg in het deeg -> de component krijgt de
        # volledige gram-opbrengst van het child, zodat de calc de child-bloem oprolt.
        raw = {
            "components": [
                _recipe(
                    "Poolish",
                    [_ing_g("Bloem", 100, 300, is_flour=True), _ing_g("Water", 100, 300)],
                )
            ],
            "recipes": [
                _recipe(
                    "Brood",
                    [_ing_g("Bloem", 100, 700, is_flour=True), _ing_g("Water", 60, 420)],
                    links=["Poolish"],
                )
            ],
        }
        confirm_import(self._import(raw), actor=self.superuser)

        brood = Recipe.objects.for_tenant(self.tenant).get(name="Brood")
        poolish = brood.components.get(child_recipe__name="Poolish").child_recipe
        self.assertEqual(koppel_g(brood, poolish.pk), Decimal("600.00"))  # 300 + 300

    @mock.patch(LOG)
    def test_circular_ref_geweigerd_niets_aangemaakt(self, _log: mock.Mock) -> None:
        raw = {
            "components": [],
            "recipes": [
                _recipe("A", [_ing("Bloem", 100, is_flour=True)], links=["B"]),
                _recipe("B", [_ing("Bloem", 100, is_flour=True)], links=["A"]),
            ],
        }
        with self.assertRaises(ConfirmError):
            confirm_import(self._import(raw), actor=self.superuser)
        # De circulaire recepten zijn NIET aangemaakt (transactie nooit gestart).
        self.assertFalse(
            Recipe.objects.for_tenant(self.tenant).filter(name__in=["A", "B"]).exists()
        )

    @mock.patch(LOG)
    def test_naam_conflict_nooit_overschreven_rest_gaat_door(self, _log: mock.Mock) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Bestaand", notes="origineel")
        raw = {
            "components": [],
            "recipes": [
                _recipe("Bestaand", [_ing("Bloem", 100, is_flour=True)]),
                _recipe("Nieuw", [_ing("Bloem", 100, is_flour=True)]),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertIn("Nieuw", result.created)
        self.assertEqual([b["name"] for b in result.blocked], ["Bestaand"])
        # Origineel onaangetast (geen tweede 'Bestaand', notes ongewijzigd).
        bestaand = Recipe.objects.for_tenant(self.tenant).filter(name="Bestaand")
        self.assertEqual(bestaand.count(), 1)
        self.assertEqual(bestaand.first().notes, "origineel")

    @mock.patch(LOG)
    def test_bloem_niet_100_geblokkeerd(self, _log: mock.Mock) -> None:
        raw = {
            "components": [],
            "recipes": [
                _recipe("Scheef", [_ing("Bloem", 80, is_flour=True), _ing("Water", 50)]),
                _recipe("Goed", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)]),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.created, ["Goed"])
        self.assertEqual([b["name"] for b in result.blocked], ["Scheef"])
        self.assertFalse(Recipe.objects.for_tenant(self.tenant).filter(name="Scheef").exists())

    @mock.patch(LOG)
    def test_voordeeg_split_met_grammen_niet_geblokkeerd(self, _log: mock.Mock) -> None:
        # Eigen bloem telt op tot 66% (33+33); de rest van de bloem zit normaal in
        # het voordeeg. In pct-modus zou de bloem=100%-check dit blokkeren. Met
        # grammen kiest confirm gram-modus -> check vuurt niet -> recept wordt gemaakt.
        raw = {
            "components": [],
            "recipes": [
                _recipe(
                    "Rogge",
                    [
                        _ing_g("Rogge bloem", 33, 1281, is_flour=True),
                        _ing_g("Rogge meel", 33, 1281, is_flour=True),
                        _ing_g("Water", 37, 1436),
                    ],
                ),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.created, ["Rogge"])
        self.assertEqual(result.blocked, [])
        self.assertTrue(Recipe.objects.for_tenant(self.tenant).filter(name="Rogge").exists())

    @mock.patch(LOG)
    def test_schoon_recept_met_grammen_zelfde_verhouding(self, _log: mock.Mock) -> None:
        # Schoon recept (bloem=100%) met grammen: gram-modus leidt de verhouding af
        # uit de grammen. Water 600 g op 1000 g bloem = 60% - de verhouding blijft.
        raw = {
            "components": [],
            "recipes": [
                _recipe(
                    "Tarwebrood",
                    [
                        _ing_g("Tarwebloem", 100, 1000, is_flour=True),
                        _ing_g("Water", 60, 600),
                    ],
                ),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.created, ["Tarwebrood"])
        recipe = Recipe.objects.for_tenant(self.tenant).get(name="Tarwebrood")
        water = recipe.recipe_ingredients.get(ingredient__name="Water")
        self.assertEqual(water.percentage, Decimal("60"))  # verhouding behouden
        self.assertEqual(water.input_mode, "gram")

    @mock.patch(LOG)
    def test_bereidingsstappen_en_notities_opgeslagen(self, _log: mock.Mock) -> None:
        # COMMIT_5: de methode-stappen (str-lijst uit de parse) worden naar
        # PreparationStep-records omgezet en de notities/tips landen op het recept.
        raw = {
            "components": [],
            "recipes": [
                _recipe(
                    "Desembrood",
                    [_ing("Bloem", 100, is_flour=True), _ing("Water", 70)],
                    steps=["Meng en autolyse", "Vouwen en bulkrijs", "Vormen en bakken"],
                    notes="Desem moet rijp zijn; zoutloos brood is geen brood.",
                ),
            ],
        }
        confirm_import(self._import(raw), actor=self.superuser)

        recipe = Recipe.objects.for_tenant(self.tenant).get(name="Desembrood")
        steps = list(
            recipe.preparation_steps.order_by("display_order").values_list("instruction", flat=True)
        )
        self.assertEqual(steps, ["Meng en autolyse", "Vouwen en bulkrijs", "Vormen en bakken"])
        self.assertEqual(recipe.notes, "Desem moet rijp zijn; zoutloos brood is geen brood.")

    @mock.patch(LOG)
    def test_lege_stap_overgeslagen_geen_crash(self, _log: mock.Mock) -> None:
        # str->dict-conversie: lege/whitespace-stappen worden niet als stap opgeslagen,
        # een onvolledige bron laat de import niet omvallen (misbruikscenario).
        raw = {
            "components": [],
            "recipes": [
                _recipe(
                    "Brood",
                    [_ing("Bloem", 100, is_flour=True)],
                    steps=["Echte stap", "   ", ""],
                ),
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.created, ["Brood"])
        recipe = Recipe.objects.for_tenant(self.tenant).get(name="Brood")
        self.assertEqual(recipe.preparation_steps.count(), 1)

    @mock.patch(LOG)
    def test_gekoppelde_child_wijst_naar_bestaand_geen_dubbele(self, _log: mock.Mock) -> None:
        # COMMIT_5: een child die aan een bestaand recept is gekoppeld (raw["links"]) wordt
        # NIET opnieuw aangemaakt; het hoofdrecept verwijst naar het bestaande recept.
        existing = self._bestaand("Levain", "Roggemeel", 150)
        raw = {
            "components": [_recipe("Levain", [_ing_g("Roggemeel", 100, 150, is_flour=True)])],
            "recipes": [
                _recipe(
                    "Desembrood",
                    [_ing_g("Bloem", 100, 1000, is_flour=True)],
                    links=["Levain"],
                )
            ],
            "links": {"levain": existing.pk},
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.created, ["Desembrood"])
        self.assertEqual(result.linked, ["Levain"])
        # Geen tweede Levain aangemaakt.
        self.assertEqual(Recipe.objects.for_tenant(self.tenant).filter(name="Levain").count(), 1)
        # Het hoofdrecept verwijst naar het BESTAANDE Levain-recept.
        brood = Recipe.objects.for_tenant(self.tenant).get(name="Desembrood")
        comp = brood.components.get()
        self.assertEqual(comp.child_recipe_id, existing.pk)
        # koppel-gewicht-COMMIT_2: de gekoppelde compositie behoudt zijn per-ouder
        # import-gewicht (Levain-eigen 150 g) i.p.v. None.
        self.assertEqual(koppel_g(brood, existing.pk), Decimal("150.00"))

    @mock.patch(LOG)
    def test_gekoppeld_subrecept_behoudt_gewicht_ook_genest(self, _log: mock.Mock) -> None:
        # koppel-gewicht-COMMIT_2: Desembrood -> Voordeeg (nieuw) -> Desem (gekoppeld aan
        # bestaand). De gekoppelde desem-compositie in het nieuwe voordeeg behoudt zijn
        # per-ouder gewicht, en dat gewicht rolt op in de voordeeg-opbrengst die het
        # hoofdrecept gebruikt (612 + 612 + 113 = 1337).
        desem = self._bestaand("Desem", "Roggemeel", 113)
        raw = {
            "components": [
                _recipe(
                    "Voordeeg",
                    [_ing_g("Speltbloem", 100, 612, is_flour=True), _ing_g("Water", 100, 612)],
                    links=["Desem"],
                ),
                _recipe("Desem", [_ing_g("Roggemeel", 100, 113, is_flour=True)]),
            ],
            "recipes": [
                _recipe(
                    "Desembrood",
                    [_ing_g("Bloem", 100, 1000, is_flour=True)],
                    links=["Voordeeg"],
                ),
            ],
            "links": {"desem": desem.pk},
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual(result.linked, ["Desem"])
        self.assertEqual(set(result.created), {"Voordeeg", "Desembrood"})

        # De geneste gekoppelde laag (Voordeeg -> Desem) behoudt zijn eigen gewicht.
        voordeeg = Recipe.objects.for_tenant(self.tenant).get(name="Voordeeg")
        desem_comp = voordeeg.components.get(child_recipe_id=desem.pk)
        self.assertEqual(koppel_g(voordeeg, desem.pk), Decimal("113.00"))

        # De volledige voordeeg-opbrengst (incl. de geneste desem) rolt op in het hoofdrecept.
        brood = Recipe.objects.for_tenant(self.tenant).get(name="Desembrood")
        self.assertEqual(koppel_g(brood, voordeeg.pk), Decimal("1337.00"))

    @mock.patch(LOG)
    def test_tenant_isolatie(self, _log: mock.Mock) -> None:
        raw = {"components": [], "recipes": [_recipe("Brood", [_ing("Bloem", 100, is_flour=True)])]}
        confirm_import(self._import(raw, tenant=self.other_tenant), actor=self.superuser)

        self.assertTrue(Recipe.objects.for_tenant(self.other_tenant).filter(name="Brood").exists())
        self.assertEqual(Recipe.objects.for_tenant(self.tenant).filter(name="Brood").count(), 0)

    @mock.patch(LOG)
    def test_log_activity_aangeroepen(self, log: mock.Mock) -> None:
        raw = {"components": [], "recipes": [_recipe("Brood", [_ing("Bloem", 100, is_flour=True)])]}
        confirm_import(self._import(raw), actor=self.superuser)

        log.assert_called_once()
        kwargs = log.call_args.kwargs
        self.assertEqual(kwargs["tenant"], self.tenant)
        self.assertEqual(kwargs["actor"], self.superuser)
        self.assertEqual(kwargs["changes"]["created"], 1)

    @mock.patch(LOG)
    def test_created_main_overzicht_alleen_hoofdrecepten_met_allergenen(
        self, _log: mock.Mock
    ) -> None:
        # Het klaar-overzicht (created_main) bevat alleen HOOFDrecepten (geen subrecepten) met
        # id + naam + allergenen, zodat de bakker ze aan producten kan koppelen.
        ing, _ = Ingredient.objects.get_or_create(tenant=self.tenant, name="Tarwebloem")
        ing.allergens = ["gluten"]
        ing.save(update_fields=["allergens"])
        raw = {
            "components": [_recipe("Poolish", [_ing("Tarwebloem", 100, is_flour=True)])],
            "recipes": [
                _recipe("Brood A", [_ing("Tarwebloem", 100, is_flour=True)], links=["Poolish"])
            ],
        }
        result = confirm_import(self._import(raw), actor=self.superuser)

        self.assertEqual([m["name"] for m in result.created_main], ["Brood A"])  # geen Poolish
        main = result.created_main[0]
        self.assertEqual(main["id"], Recipe.objects.for_tenant(self.tenant).get(name="Brood A").pk)
        self.assertIn("gluten", main["allergens"])
        self.assertTrue(result.all_done)

    @mock.patch(LOG)
    def test_gedeeltelijke_bevestiging_houdt_import_open(self, _log: mock.Mock) -> None:
        # Stranding-fix: alleen Brood A bevestigen laat de import OP review (Brood B blijft staan),
        # i.p.v. de import te sluiten en Brood B kwijt te maken.
        raw = {
            "components": [],
            "recipes": [
                _recipe("Brood A", [_ing("Tarwebloem", 100, is_flour=True)]),
                _recipe("Brood B", [_ing("Tarwebloem", 100, is_flour=True)]),
            ],
        }
        imp = self._import(raw)
        result = confirm_import(imp, actor=self.superuser, recipe_indices=[0])

        self.assertFalse(result.all_done)
        imp.refresh_from_db()
        self.assertEqual(imp.status, "review")  # nog niet dicht
        self.assertTrue(imp.raw_parse["recipes"][0].get("confirmed_recipe_id"))
        self.assertFalse(imp.raw_parse["recipes"][1].get("confirmed_recipe_id"))
        self.assertEqual([m["name"] for m in result.created_main], ["Brood A"])

    @mock.patch(LOG)
    def test_tweede_ronde_koppelt_gedeeld_voordeeg_niet_opnieuw(self, _log: mock.Mock) -> None:
        # Brood A en B delen Poolish. A bevestigen (maakt Poolish), dan B in een tweede ronde:
        # Poolish wordt NIET opnieuw aangemaakt maar hergekoppeld (via persisted raw["links"]),
        # en nu alles klaar is sluit de import.
        raw = {
            "components": [_recipe("Poolish", [_ing("Tarwebloem", 100, is_flour=True)])],
            "recipes": [
                _recipe("Brood A", [_ing("Tarwebloem", 100, is_flour=True)], links=["Poolish"]),
                _recipe("Brood B", [_ing("Tarwebloem", 100, is_flour=True)], links=["Poolish"]),
            ],
        }
        imp = self._import(raw)
        confirm_import(imp, actor=self.superuser, recipe_indices=[0])
        imp.refresh_from_db()
        result = confirm_import(imp, actor=self.superuser, recipe_indices=[1])

        self.assertEqual(Recipe.objects.for_tenant(self.tenant).filter(name="Poolish").count(), 1)
        brood_b = Recipe.objects.for_tenant(self.tenant).get(name="Brood B")
        self.assertTrue(brood_b.components.filter(child_recipe__name="Poolish").exists())
        imp.refresh_from_db()
        self.assertEqual(imp.status, "confirmed")
        self.assertTrue(result.all_done)

    @mock.patch(LOG)
    def test_querybudget_geen_n_plus_1(self, _log: mock.Mock) -> None:
        raw = {
            "components": [
                _recipe("Poolish", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)])
            ],
            "recipes": [
                _recipe(
                    "Brood A",
                    [_ing("Tarwe", 100, is_flour=True), _ing("Water", 60)],
                    links=["Poolish"],
                ),
            ],
        }
        imp = self._import(raw)
        with self.assertNumQueries(EXPECTED_CONFIRM_QUERIES):
            confirm_import(imp, actor=self.superuser)


# Gemeten querybudget voor de vaste fixture (1 voordeeg + 1 recept met component).
# Pin tegen N+1-regressie: existing-names is 1 query, niet per recept. De categorie-toekenning
# is een get_or_create per aangemaakt recept (on-demand, met savepoints), O(recepten) en
# bewust - geen N+1. De klaar-overzicht-opbouw (created_main) voegt 1 fetch + een allergenen-
# aggregatie per HOOFDrecept toe (recursief over subrecepten); O(hoofdrecepten), bewust voor de
# interactieve, kleine import - geen onbegrensde N+1.
# 30 aug 2026: 49 -> 50. Het aanmaken van een ingredient loopt nu via
# ``ingredient_crud.get_or_create_ingredient``: de losse allergenen-UPDATE verdwijnt (zit in
# ``create_ingredient``) en er komt een changelog-regel bij. De INSERT staat in een savepoint,
# zodat een gelijktijdige aanmaak (unique-constraint) de recept-save niet meesleept; dat kost
# per aangemaakt ingredient een SAVEPOINT + RELEASE. O(ingredienten), geen N+1.
# Sinds ADR-0027 legt elke aanmaak de rekenwijze vast (regels, koppels, meel van het kind,
# vastleggen): een vast aantal per aangemaakt recept, O(recepten), geen N+1.
# 5 dec 2026: 57 -> 61. Een nieuw recept zonder stuksgewicht krijgt zijn getypte grammen als
# batchgewicht (``leg_getypte_batch_vast``): twee leesqueries per aangemaakt recept (regels en
# koppels), O(recepten), geen N+1.
# 5 dec 2026 (avond): 61 -> 57. De kuip is weg (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c); de import beslist
# zelf over per batch en slaat die stap over (``getypte_batch=False``).
# 8 dec 2026 (R11b): 57 -> 87. Bevestigen schrijft via de structuuropslag van het scherm
# (``sla_structuur_op``: vorm lezen, kind lezen, ``pas_toe``, ``schrijf_vorm``); een vast aantal
# per aangemaakt recept, O(recepten), geen N+1.
# 9 dec 2026: 87 -> 89. Per aangemaakt recept één update van last_used_at van zijn ingrediënten
# (zoals de oude rij-aanmaak deed; de weg via de vorm zette het niet). Eén query per recept, geen N+1.
# 10 dec 2026 (fixronde E): 89 -> 90. Een nieuw koppel telt in hoeveel recepten het subrecept al
# zit (``kind_info.ouders``; koude blik f87a5ff34 L1): één query per gekoppeld subrecept.
EXPECTED_CONFIRM_QUERIES = 90


class ConfirmCategoryTests(TwoTenantTestCase):
    """Een geimporteerd recept krijgt een categorie (rol wint, dan recipe_type, dan Overig)."""

    def setUp(self) -> None:
        super().setUp()
        # Geen seed nodig: confirm maakt de categorie on-demand aan (get_or_create).
        self.superuser = User.objects.create_superuser("cat_super", "cat@x.nl", "pw123456")

    def _import(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _cat(self, name: str) -> str | None:
        recipe = Recipe.objects.for_tenant(self.tenant).get(name=name)
        return recipe.category.name if recipe.category else None

    @mock.patch(LOG)
    def test_dough_krijgt_brood(self, _log: mock.Mock) -> None:
        node = _recipe("Tarwebrood", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)])
        node["recipe_type"] = "dough"
        confirm_import(self._import({"recipes": [node]}), actor=self.superuser)
        self.assertEqual(self._cat("Tarwebrood"), "Brood")

    @mock.patch(LOG)
    def test_cake_krijgt_gebak(self, _log: mock.Mock) -> None:
        node = _recipe("Roombotercake", [_ing("Bloem", 100, is_flour=True), _ing("Suiker", 50)])
        node["recipe_type"] = "cake"
        confirm_import(self._import({"recipes": [node]}), actor=self.superuser)
        self.assertEqual(self._cat("Roombotercake"), "Gebak")

    @mock.patch(LOG)
    def test_onbekend_type_krijgt_overig(self, _log: mock.Mock) -> None:
        node = _recipe("Mysterie", [_ing("Bloem", 100, is_flour=True)])
        confirm_import(self._import({"recipes": [node]}), actor=self.superuser)
        self.assertEqual(self._cat("Mysterie"), "Overig")

    @mock.patch(LOG)
    def test_voordeeg_krijgt_voordeeg_hoofdrecept_brood(self, _log: mock.Mock) -> None:
        poolish = _recipe("Poolish", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)])
        poolish["role"] = "voorbereiding"
        brood = _recipe(
            "Desembrood",
            [_ing("Tarwe", 100, is_flour=True), _ing("Water", 60)],
            links=["Poolish"],
        )
        brood["recipe_type"] = "dough"
        confirm_import(
            self._import({"components": [poolish], "recipes": [brood]}), actor=self.superuser
        )
        self.assertEqual(self._cat("Desembrood"), "Brood")
        self.assertEqual(self._cat("Poolish"), "Voordeeg")


class ConfirmBasisdeegWrapperTests(TwoTenantTestCase):
    """Import basisdeeg-variant: een node met basisdeeg-target wordt een wrapper
    (basisdeeg als rest-gewicht + alleen de echte extra's) i.p.v. een dubbel deeg; de
    gedekte sublagen worden gedropt (anti-dubbeltel). Pain Germé = Liberté + Soaker."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("bd_super", "b@x.nl", "pw123456")
        # Bestaand deeg in de tenant: Liberté (eigen basis + gedeeld voordeeg) dient als
        # basisdeeg-bron; het voordeeg is de gedekte sublaag.
        self.voordeeg = create_recipe(
            tenant=self.tenant,
            name="BD Voordeeg",
            ingredients=[
                IngredientInput(
                    ingredient_name="Speltbloem",
                    amount_grams=Decimal("100"),
                    input_mode="gram",
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Water",
                    amount_grams=Decimal("100"),
                    input_mode="gram",
                    display_order=1,
                ),
            ],
        )
        self.liberte = create_recipe_with_components(
            tenant=self.tenant,
            name="BD Basisdeeg",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("1000"),
                    input_mode="gram",
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Water",
                    amount_grams=Decimal("530"),
                    input_mode="gram",
                    display_order=1,
                ),
                IngredientInput(
                    ingredient_name="Zout",
                    amount_grams=Decimal("20"),
                    input_mode="gram",
                    display_order=2,
                ),
            ],
            components=[
                ComponentInput(
                    child_recipe_id=self.voordeeg.id,
                    role=ComponentRole.VOORBEREIDING,
                    amount_grams=Decimal("400"),
                    display_order=0,
                )
            ],
        )

    def _import(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="germe.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _germe_raw(self, *, with_target: bool, conflict: str | None = None) -> dict[str, Any]:
        raw: dict[str, Any] = {
            # Lijnzaad is de basis van de soaker (100 %): een soaker zonder meel in procenten weigert
            # aanmaken sinds 9 dec (productowner "2a").
            "components": [_recipe("BD Soaker", [_ing("Lijnzaad", 100, is_flour=True)])],
            "recipes": [
                _recipe(
                    "BD Variant",
                    [
                        _ing("Tarwebloem", 100, is_flour=True),
                        _ing("Water", 54.5),
                        _ing("Zout", 2),
                    ],
                    links=["BD Voordeeg", "BD Soaker"],
                    conflict=conflict,
                )
            ],
            # C3 schrijft de gedekte sublaag óók in links (de-dup met het bestaande voordeeg).
            "links": {normalize_name("BD Voordeeg"): self.voordeeg.id},
        }
        if with_target:
            raw["basisdeeg"] = {
                normalize_name("BD Variant"): {
                    "target": self.liberte.id,
                    "covered": [normalize_name("BD Voordeeg")],
                    "extras": ["Soaker"],
                }
            }
        return raw

    @mock.patch(LOG)
    def test_basisdeeg_target_maakt_wrapper(self, _log: mock.Mock) -> None:
        confirm_import(self._import(self._germe_raw(with_target=True)), actor=self.superuser)
        pain = Recipe.objects.for_tenant(self.tenant).get(name="BD Variant")

        # (a) 0 eigen basis-ingredienten (het basisdeeg levert ze als rest-gewicht).
        self.assertEqual(pain.recipe_ingredients.count(), 0)
        # (c) precies 1 basisdeeg-compositie naar het bestaande Liberté.
        basisdeeg = pain.components.filter(role=ComponentRole.BASISDEEG)
        self.assertEqual(basisdeeg.count(), 1)
        link = basisdeeg.get()
        self.assertEqual(link.child_recipe_id, self.liberte.id)
        # Rest-gewicht: geen pct én geen grammen (anders verdringende extra fout).
        self.assertIsNone(link.percentage)
        self.assertIsNone(link.amount_grams)
        # (b) GEEN eigen voordeeg-link (komt via het basisdeeg -> anti-dubbeltel).
        self.assertFalse(pain.components.filter(child_recipe=self.voordeeg).exists())
        # (d) De Soaker blijft als echte extra een eigen compositie.
        self.assertTrue(pain.components.filter(child_recipe__name="BD Soaker").exists())

    @mock.patch(LOG)
    def test_zonder_target_ongewijzigd(self, _log: mock.Mock) -> None:
        """Regressie: dezelfde import zónder basisdeeg-sleutel = oud gedrag (eigen basis +
        eigen voordeeg-link, geen basisdeeg-compositie)."""
        confirm_import(self._import(self._germe_raw(with_target=False)), actor=self.superuser)
        pain = Recipe.objects.for_tenant(self.tenant).get(name="BD Variant")

        self.assertEqual(pain.recipe_ingredients.count(), 3)
        self.assertFalse(pain.components.filter(role=ComponentRole.BASISDEEG).exists())
        self.assertTrue(pain.components.filter(child_recipe=self.voordeeg).exists())

    @mock.patch(LOG)
    def test_skip_met_target_geen_emit(self, _log: mock.Mock) -> None:
        """De conflict-grendel wint: een geskipte node met target wordt NIET aangemaakt
        (de basisdeeg-emit zit op het create-pad, ná de skip-check)."""
        result = confirm_import(
            self._import(self._germe_raw(with_target=True, conflict="skip")), actor=self.superuser
        )
        self.assertFalse(Recipe.objects.for_tenant(self.tenant).filter(name="BD Variant").exists())
        self.assertTrue(any(b["name"] == "BD Variant" for b in result.blocked))

    @mock.patch(LOG)
    def test_gram_extra_wordt_percentage_van_hoofddeeg_bloem(self, _log: mock.Mock) -> None:
        """Gram-based import: de extra wordt opgeslagen als % van de hoofddeeg-bloem (schaalt
        mee), niet als vast amount_grams. Hoofddeeg meel 1000 g + soaker 200 g -> 20%."""
        raw = {
            "components": [_recipe("GS Soaker", [_ing_g("Lijnzaad", 100, 200)])],
            "recipes": [
                _recipe(
                    "GV Variant",
                    [_ing_g("Tarwebloem", 100, 1000, is_flour=True), _ing_g("Water", 60, 600)],
                    links=["GS Soaker"],
                )
            ],
            "basisdeeg": {
                normalize_name("GV Variant"): {
                    "target": self.liberte.id,
                    "covered": [],
                    "extras": ["GS Soaker"],
                }
            },
        }
        confirm_import(self._import(raw), actor=self.superuser)
        variant = Recipe.objects.for_tenant(self.tenant).get(name="GV Variant")
        soaker = variant.components.get(child_recipe__name="GS Soaker")
        # 200 g soaker / 1000 g bloem = 20% van de hoofddeeg-bloem; grammen weg.
        self.assertEqual(soaker.percentage, Decimal("20.00"))
        self.assertIsNone(soaker.amount_grams)

    @mock.patch(LOG)
    def test_pct_only_import_valt_terug_op_grammen(self, _log: mock.Mock) -> None:
        """Pct-only-import (geen gram-bloem in de node) -> geen omrekening, extra blijft
        zoals-ie is (bekende beperking, gelogd). Geen crash, wrapper wel gebouwd."""
        confirm_import(self._import(self._germe_raw(with_target=True)), actor=self.superuser)
        pain = Recipe.objects.for_tenant(self.tenant).get(name="BD Variant")
        soaker = pain.components.get(child_recipe__name="BD Soaker")
        # Pct-only -> geen gram-yield -> geen pct-omrekening (fail-safe fallback).
        self.assertIsNone(soaker.percentage)
