"""Het detail-antwoord van een versie of proef uit haar snapshot, zonder te schrijven (R14e).

De snapshots worden standen in het geheugen (``bekijk_standen``); een ``Lezer`` leest per recept
rijen, koppels en stappen uit de stand, of uit de tabellen. Zelfde vorm als de live leesweg
(``build_recipe_detail_payload``); de view kiest. Wat herstel letterlijk terugzet (categorie,
invoermodus, voorraad, uitgang, stappen) en de productgetallen komen uit de snapshot. Een regel
draagt het id van de rij die herstel zou gebruiken (negatief voor een nieuwe, zoals het rekenblad
van de versie); een nieuwe koppeling of stap heeft geen id. ``updated_at`` blijft die van live.
Een deeg dat niet eenduidig is (eigenaar R7c): de oude weg (``versie_op_de_oude_weg``).

# audit: geen gebruikersactie - alleen lezen
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from recipes.models import Recipe, RecipeCategory, RecipeComposition, RecipeIngredient
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.stand import Bron, NietEenduidig, Stand
from recipes.services.getal_tonen import als_float, gram_tonen, procent_tonen

if TYPE_CHECKING:
    from recipes.services.recipe_calc import NestedRecipeInfo

# Velden die herstel letterlijk terugzet en die het detail toont (buiten de vorm).
_LETTERLIJK = ("input_mode", "houd_voorraad", "uitgang")


def versie_detail(recipe: Recipe, tenant: Any, versie: RecipeVersion) -> dict[str, Any]:
    """Het detail-antwoord van *recipe* in de stand van *versie* (zonder ``versie``-blok).

    In gebruik: het gewone antwoord. Leest alleen.
    """
    from recipes.services.recept_versie_dag import bekijk_standen, versie_op_de_oude_weg
    from recipes.views.recipe_read import build_recipe_detail_payload, recipe_detail_queryset

    def live() -> dict[str, Any]:
        vers = recipe_detail_queryset().get(pk=recipe.pk, tenant=tenant)
        return build_recipe_detail_payload(vers, tenant)

    if versie.status == RecipeVersionStatus.IN_GEBRUIK:
        return live()
    try:
        standen = bekijk_standen(versie, regel_ids=True)
    except NietEenduidig:
        return versie_op_de_oude_weg(versie, live)
    return _uit_standen(recipe, tenant, versie, standen)


def _snapshots(versie: RecipeVersion) -> dict[int, dict[str, Any]]:
    """Per recept de snapshot die herstel zou wegzetten (de kindproeven, dan de versie)."""
    from recipes.services.recept_subrecept import actieve_kindproeven

    uit: dict[int, dict[str, Any]] = {}
    if versie.status in (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND):
        uit = {kind.recipe_id: kind.snapshot for kind in actieve_kindproeven(versie)}
    uit[versie.recipe_id] = versie.snapshot
    return uit


class Lezer:
    """Rijen, koppels en stappen per recept: uit zijn stand, anders uit de tabellen.

    Dezelfde vragen als ``aggregate_recipe_allergens`` stelt (``regels``, ``koppels``), zodat
    allergenen en het detail dezelfde boom zien.
    """

    def __init__(
        self, tenant_id: int, standen: Mapping[int, Stand], snapshots: Mapping[int, Any]
    ) -> None:
        self.bron = Bron.uit(tenant_id, standen) if standen else None
        self._snapshots = snapshots
        self._kopie: dict[int, Recipe] = {}

    def _knoop(self, recept_id: int) -> Any:
        return self.bron.rijen(recept_id) if self.bron is not None else None

    def recept(self, recept: Recipe) -> Recipe:
        """*recept* met de velden van zijn stand en de letterlijke velden van zijn snapshot."""
        if self.bron is None or self._knoop(recept.pk) is None:
            return recept
        if recept.pk not in self._kopie:
            kopie = copy.copy(self.bron.recept(recept, None))
            kopie._state = copy.copy(recept._state)
            kopie._state.fields_cache = {}
            r = self._snapshots[recept.pk]["recept"]
            for veld in _LETTERLIJK:
                if veld in r:
                    setattr(kopie, veld, r[veld])
            kopie.category = (
                RecipeCategory.objects.filter(
                    pk=r["category_id"], tenant_id=recept.tenant_id
                ).first()
                if r.get("category_id")
                else None
            )
            self._kopie[recept.pk] = kopie
        return self._kopie[recept.pk]

    def regels(self, recept: Recipe) -> list[Any]:
        knoop = self._knoop(recept.pk)
        if knoop is None:
            return list(
                RecipeIngredient.objects.filter(recipe_id=recept.pk)
                .select_related("ingredient")
                .order_by("display_order")
            )
        assert self.bron is not None
        invoer = _invoerstand(self._snapshots[recept.pk]["regels"])
        uit = []
        for r in sorted(knoop.regels, key=lambda r: r.display_order):
            uit.append(
                SimpleNamespace(
                    id=r.regel_id,
                    pk=r.regel_id,
                    ingredient=self.bron.ingredient(r.ingredient_id),
                    ingredient_id=r.ingredient_id,
                    percentage=r.percentage,
                    amount_grams=r.amount_grams,
                    input_mode=invoer(r),
                    is_flour=r.is_flour,
                    is_weekwater=r.is_weekwater,
                    display_order=r.display_order,
                )
            )
        return uit

    def koppels(self, recept: Recipe) -> list[tuple[Any, Recipe]]:
        """(koppel, subrecept) in volgorde; het subrecept in zijn eigen stand."""
        knoop = self._knoop(recept.pk)
        if knoop is None:
            paren = [
                (comp, comp.child_recipe)
                for comp in RecipeComposition.objects.filter(parent_recipe_id=recept.pk)
                .select_related("child_recipe")
                .order_by("display_order")
            ]
        else:
            assert self.bron is not None
            live = dict(
                RecipeComposition.objects.filter(parent_recipe_id=recept.pk).values_list(
                    "child_recipe_id", "pk"
                )
            )
            paren = [
                (replace(k, pk=live.get(k.child_recipe_id)), self.bron.kind(k.child_recipe_id))
                for k in sorted(knoop.koppels, key=lambda k: k.display_order)
            ]
        return [(koppel, self.recept(kind)) for koppel, kind in paren]

    def stappen(self, recept: Recipe) -> list[dict[str, Any]]:
        from recipes.views.recipe_read import _step_dicts

        live = _step_dicts(recept.preparation_steps.order_by("display_order", "pk"))
        if self._knoop(recept.pk) is None:
            return live
        stappen = self._snapshots[recept.pk]["stappen"]
        if [{k: v for k, v in s.items() if k != "id"} for s in live] == stappen:
            return live
        return [{"id": None, **s} for s in stappen]


def _invoerstand(snapshotregels: list[dict[str, Any]]) -> Any:
    """``behoud_invoerstand`` na het letterlijke herstel: een regel waarvan percentage en gewicht
    gelijk zijn aan de snapshotrij van hetzelfde ingrediënt, houdt diens invoerstand."""
    from recipes.services.calc.schrijf import zelfde_getal

    vrij: dict[int, list[dict[str, Any]]] = {}
    for rij in sorted(snapshotregels, key=lambda r: r["display_order"]):
        vrij.setdefault(rij["ingredient_id"], []).append(rij)

    def stand(regel: Any) -> str:
        kandidaten = vrij.get(regel.ingredient_id)
        oud = kandidaten.pop(0) if kandidaten else None
        if (
            oud is not None
            and zelfde_getal(RecipeIngredient, "percentage", oud["percentage"], regel.percentage)
            and zelfde_getal(
                RecipeIngredient, "amount_grams", oud["amount_grams"], regel.amount_grams
            )
        ):
            return str(oud.get("input_mode") or regel.input_mode)
        return str(regel.input_mode)

    return stand


def _gebruikt(lezer: Lezer, recept: Recipe, kind_ids: list[int], standen: Any) -> dict[int, int]:
    """In hoeveel actieve recepten elk subrecept zit, na herstel: de koppels van recepten met een
    stand komen uit die stand."""
    if not kind_ids:
        return {}
    paren: set[tuple[int, int]] = set(
        RecipeComposition.objects.filter(
            child_recipe_id__in=kind_ids,
            parent_recipe__tenant_id=recept.tenant_id,
            parent_recipe__is_active=True,
        )
        .exclude(parent_recipe_id__in=list(standen))
        .values_list("parent_recipe_id", "child_recipe_id")
    )
    actief = set(
        Recipe.objects.filter(
            pk__in=list(standen), tenant_id=recept.tenant_id, is_active=True
        ).values_list("pk", flat=True)
    )
    for ouder in actief:
        for koppel, _kind in lezer.koppels(Recipe(pk=ouder, tenant_id=recept.tenant_id)):
            if koppel.child_recipe_id in kind_ids:
                paren.add((ouder, koppel.child_recipe_id))
    uit: dict[int, int] = {}
    for _ouder, kind in paren:
        uit[kind] = uit.get(kind, 0) + 1
    return uit


def _componenten(lezer: Lezer, recept: Recipe, standen: Any) -> list[dict[str, Any]]:
    """Zoals ``recipe_read._component_dicts``, op de lezer."""
    from recipes.services.recept_eenheid import eenheden_van
    from recipes.views.recipe_read import _ingredient_dict

    paren = lezer.koppels(recept)
    gebruikt = _gebruikt(lezer, recept, [k.child_recipe_id for k, _ in paren], standen)
    return [
        {
            # Een koppel dat alleen in de proef bestaat: min het subrecept-id; proef_getypt
            # vertaalt dat na het herstel (koude blik 7f7b4953d, M2).
            "koppel_id": koppel.pk if koppel.pk is not None else -kind.id,
            "child_recipe_id": kind.id,
            "child_recipe_name": kind.name,
            "used_in_count": gebruikt.get(kind.id, 0),
            "role": koppel.role,
            "is_main_dough_ingredient": koppel.is_main_dough_ingredient,
            "display_order": koppel.display_order,
            "amount_grams": als_float(gram_tonen(koppel.amount_grams)),
            "percentage": als_float(procent_tonen(koppel.percentage)),
            "prep_time_hours": kind.prep_time_hours,
            "ingredients": [_ingredient_dict(ri) for ri in lezer.regels(kind)],
            "preparation_steps": lezer.stappen(kind),
            # g of kg staat buiten de versies: de keuze van het subrecept zoals hij nu is.
            "eenheden": eenheden_van(kind),
        }
        for koppel, kind in paren
    ]


def _genest(
    lezer: Lezer, recept: Recipe, diepte: int = 0, via: str | None = None, max_diepte: int = 5
) -> list[NestedRecipeInfo]:
    """Zoals ``get_all_nested_compositions``, op de lezer."""
    from decimal import Decimal

    from recipes.services.recipe_allergens import genest_regel
    from recipes.services.recipe_calc import NestedRecipeInfo

    if diepte >= max_diepte:
        return []
    uit: list[NestedRecipeInfo] = []
    for koppel, kind in lezer.koppels(recept):
        uit.append(
            NestedRecipeInfo(
                recipe_id=kind.id,
                recipe_name=kind.name,
                depth=diepte,
                via=via,
                parent_recipe_id=recept.pk,
                prep_time_hours=kind.prep_time_hours,
                ingredients=[genest_regel(ri) for ri in lezer.regels(kind)],
                scale_factor=Decimal("1"),
                composition_percentage=als_float(procent_tonen(koppel.percentage)),
            )
        )
        uit.extend(_genest(lezer, kind, diepte + 1, kind.name, max_diepte))
    return uit


def _uit_standen(
    recipe: Recipe, tenant: Any, versie: RecipeVersion, standen: dict[int, Stand]
) -> dict[str, Any]:
    from recipes.services.recipe_calc import nested_compositions_for_display
    from recipes.views.recipe_read import (
        _ingredient_dict,
        nested_dicts,
        receptvelden,
        zijpaneel,
    )

    lezer = Lezer(tenant.pk, standen, _snapshots(versie))
    bron = lezer.bron  # één keer opgelost, voor elke berekening hieronder
    kop = lezer.recept(recipe)
    payload = {
        **receptvelden(kop),
        "ingredients": [_ingredient_dict(ri) for ri in lezer.regels(kop)],
        "components": _componenten(lezer, kop, standen),
        "nested_compositions": nested_dicts(
            nested_compositions_for_display(kop, bron, _genest(lezer, kop))
        ),
        "preparation_steps": lezer.stappen(kop),
        **zijpaneel(kop, tenant, bron, lezer),
    }
    # Herstel zet de productgetallen van de snapshot op de gekoppelde producten.
    getallen = {p["product_id"]: p for p in versie.snapshot.get("producten", [])}
    for product in payload["linked_products"]:
        if product["id"] in getallen:
            product["weight_grams"] = getallen[product["id"]].get("weight_grams")
    return payload
