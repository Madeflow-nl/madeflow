"""Rekenen op een stand in het geheugen, zonder te schrijven (COMMIT_R14b, ADR-0028).

Een ``Stand`` is de vorm van een recept zoals hij niet in de tabellen staat: een snapshot (proef,
gepland, eerder) of een vorm uit ``pas_toe``. ``bereken(recept, vraag, standen={id: stand})``
rekent erop; per recept kijkt de bouwer van de payload eerst in de standen en leest anders de
tabellen. Zo hoeven werkvel, versiescherm, gevolgen en voorbeeld niet meer te herstellen en terug
te draaien (R14c, R14d).

Een snapshot wordt een stand via ``stand_uit_snapshot``: dezelfde weg als herstel (R6g), maar in
het geheugen. De rijen van de snapshot gaan letterlijk door ``lezen.vorm_uit`` (de enige plek
waar rijen een vorm worden), de rekenwijze komt uit de snapshot of uit ``bepaal`` op die rijen, de
batch uit de snapshot of zoals de migratie van R3 hem vulde (``batch_vullen``, op de rijen).
Daarna staan de rijen zoals ``schrijf_vorm`` ze zou wegzetten (``gewenst_uit_vorm``).

Tenant-veilig (ADR-0008): een stand, ingrediënt of subrecept van een andere bakkerij is een
``ValidationError``; er wordt dan niets gerekend.

# audit: geen gebruikersactie - alleen lezen
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db.models import Count

from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe.vorm import Vorm

if TYPE_CHECKING:
    from django.db import models

    from recipes.services.calc.types import IngredientPayload

# De velden die herstel letterlijk uit de snapshot terugzet en die het rekenen leest.
_SNAPSHOTVELDEN = (
    "prep_time_hours",
    "default_quantity",
    "production_loss",
    "bake_loss",
    "batch_invoer",
    "final_weight",
)
_GETALLEN = frozenset({"production_loss", "bake_loss", "final_weight", "batch_g"})


@dataclass(frozen=True)
class Stand:
    """Een recept zoals het niet in de tabellen staat.

    ``alleen_onder``: een subrecept met bereik "eigen" (``recept_subrecept``): de stand geldt
    alleen direct onder dit hoofdrecept; leeg = overal ("alle"). ``naam`` en
    ``bereidingstijd``: zoals in de snapshot; leeg = die van het recept.
    """

    vorm: Vorm
    alleen_onder: int | None = None
    naam: str | None = None
    bereidingstijd: int | None = None


class NietEenduidig(ValueError):
    """Het deeg is ook op de snapshotrijen niet eenduidig: herstel laat zo'n snapshot letterlijk
    staan (tot R7c), en dat is geen vorm. De aanroeper rekent dan zoals vóór R14b."""


@dataclass(frozen=True)
class _Regel:
    """Een ingrediëntregel in het geheugen (``lezen.RegelRij``)."""

    pk: Any
    ingredient_id: int
    percentage: Decimal | None
    amount_grams: Decimal | None
    is_flour: bool
    is_weekwater: bool
    display_order: int
    input_mode: str
    # Het regel-id in de uitkomst: het echte id, of negatief voor een regel zonder rij.
    regel_id: int


@dataclass(frozen=True)
class _Koppel:
    """Een koppeling in het geheugen (``lezen.KoppelRij``)."""

    pk: Any
    child_recipe_id: int
    role: str
    rekenwijze: str
    percentage: Decimal | None
    amount_grams: Decimal | None
    is_main_dough_ingredient: bool
    display_order: int


@dataclass(frozen=True)
class _Knoop:
    """Eén recept als rijen en velden, zoals ze na herstel in de tabellen zouden staan."""

    regels: tuple[_Regel, ...]
    koppels: tuple[_Koppel, ...]
    velden: dict[str, Any]
    alleen_onder: int | None = None


def _opgeslagen(model: type[models.Model], veld: str, waarde: Any) -> Any:
    """De waarde zoals de database hem teruggeeft (afgerond op de kolom)."""
    from recipes.services.calc.schrijf import _zoals_opgeslagen

    uit = _zoals_opgeslagen(model, veld, waarde)
    return Decimal(uit) if isinstance(uit, str) else uit


def _getal(waarde: Any) -> Decimal | None:
    return Decimal(str(waarde)) if waarde not in (None, "") else None


def _knoop_uit_stand(stand: Stand) -> _Knoop:
    """De rijen zoals ``schrijf_vorm`` ze voor deze vorm zou wegzetten."""
    from recipes.services.calc.schrijf import gewenst_uit_vorm

    vorm = stand.vorm
    gewenste_regels, gewenste_koppels = gewenst_uit_vorm(vorm)
    regels = tuple(
        _Regel(
            pk=r.sleutel,
            ingredient_id=g.ingredient_id,
            percentage=_opgeslagen(RecipeIngredient, "percentage", g.percentage),
            amount_grams=_opgeslagen(RecipeIngredient, "amount_grams", g.amount_grams),
            is_flour=g.is_flour,
            is_weekwater=g.is_weekwater,
            display_order=g.display_order,
            input_mode=g.input_mode,
            regel_id=r.sleutel if isinstance(r.sleutel, int) else -(i + 1),
        )
        for i, (r, g) in enumerate(
            zip(sorted(vorm.regels, key=lambda r: r.volgorde), gewenste_regels, strict=True)
        )
    )
    koppels = tuple(
        _Koppel(
            pk=k.sleutel,
            child_recipe_id=g.child_recipe_id,
            role=g.role,
            rekenwijze=k.rekenwijze,
            percentage=_opgeslagen(RecipeComposition, "percentage", g.percentage),
            amount_grams=_opgeslagen(RecipeComposition, "amount_grams", g.amount_grams),
            is_main_dough_ingredient=g.is_main_dough_ingredient,
            display_order=g.display_order,
        )
        for k, g in zip(vorm.koppels, gewenste_koppels, strict=True)
    )
    velden: dict[str, Any] = {
        "rekenwijze": vorm.rekenwijze,
        "batch_g": vorm.batch_g,
        "final_weight": vorm.stuk,
        "default_quantity": vorm.aantal,
        "production_loss": vorm.productieverlies,
        "bake_loss": vorm.bakverlies,
        "batch_invoer": vorm.per_batch,
    }
    if stand.naam is not None:
        velden["name"] = stand.naam
    if stand.bereidingstijd is not None:
        velden["prep_time_hours"] = stand.bereidingstijd
    return _Knoop(regels, koppels, _afgerond(velden), stand.alleen_onder)


def _afgerond(velden: dict[str, Any]) -> dict[str, Any]:
    return {v: _opgeslagen(Recipe, v, w) if v in _GETALLEN else w for v, w in velden.items()}


class Bron:
    """De standen van één berekening, opgelost: per recept de rijen uit de stand of de tabellen.

    Ingrediënten en subrecepten van alle standen komen in één query elk; alles wordt tegen de
    bakkerij gecontroleerd.

    Raises:
        ValidationError: een stand, ingrediënt of subrecept van een andere bakkerij.
    """

    def __init__(self, tenant_id: int, knopen: Mapping[int, _Knoop]) -> None:
        self.tenant_id = tenant_id
        self._knopen = dict(knopen)
        ing_ids = {r.ingredient_id for k in self._knopen.values() for r in k.regels}
        recept_ids = set(self._knopen) | {
            k.child_recipe_id for kn in self._knopen.values() for k in kn.koppels
        }
        self._ingredienten = (
            {i.pk: i for i in Ingredient.objects.filter(pk__in=ing_ids, tenant_id=tenant_id)}
            if ing_ids
            else {}
        )
        self._recepten = (
            {r.pk: r for r in Recipe.objects.filter(pk__in=recept_ids, tenant_id=tenant_id)}
            if recept_ids
            else {}
        )
        if (
            set(self._ingredienten) != ing_ids
            or set(self._recepten) != recept_ids
            or any(i.tenant_id != tenant_id for i in self._ingredienten.values())
            or any(r.tenant_id != tenant_id for r in self._recepten.values())
        ):
            raise ValidationError("Een stand gebruikt iets van een andere bakkerij.")

    @classmethod
    def uit(cls, tenant_id: int, standen: Mapping[int, Stand]) -> Bron:
        if any(
            s.vorm.recept_id != pk or s.vorm.tenant_id != tenant_id for pk, s in standen.items()
        ):
            raise ValidationError("Een stand hoort bij een ander recept of een andere bakkerij.")
        return cls(tenant_id, {pk: _knoop_uit_stand(s) for pk, s in standen.items()})

    def _knoop(self, recept_id: int, ouder: int | None) -> _Knoop | None:
        knoop = self._knopen.get(recept_id)
        if knoop is None or knoop.alleen_onder not in (None, ouder):
            return None
        return knoop

    def kind(self, recept_id: int) -> Recipe:
        kind: Recipe = self._recepten[recept_id]
        return kind

    def rijen(self, recept_id: int, ouder: int | None = None) -> _Knoop | None:
        """De rijen en velden van *recept_id* zoals herstel ze zou wegzetten; None = de tabellen
        (het detail van een versie leest ze, R14e)."""
        return self._knoop(recept_id, ouder)

    def ingredient(self, ingredient_id: int) -> Ingredient:
        ingredient: Ingredient = self._ingredienten[ingredient_id]
        return ingredient

    def recept(self, recept: Recipe, ouder: int | None) -> Recipe:
        """*recept* met de velden van zijn stand (een kopie in het geheugen, nooit opgeslagen)."""
        knoop = self._knoop(recept.pk, ouder)
        if knoop is None:
            return recept
        kopie: Recipe = copy.copy(recept)
        for veld, waarde in knoop.velden.items():
            setattr(kopie, veld, waarde)
        return kopie

    def regels(self, recept: Recipe, ouder: int | None) -> tuple[IngredientPayload, ...]:
        from recipes.services.calc.payload_io import _build_ingredients, ingredient_payload

        knoop = self._knoop(recept.pk, ouder)
        if knoop is None:
            return _build_ingredients(recept)
        return tuple(
            ingredient_payload(r, self._ingredienten[r.ingredient_id], r.regel_id)
            for r in sorted(knoop.regels, key=lambda r: r.display_order)
        )

    def koppels(self, recept: Recipe, ouder: int | None) -> list[tuple[Any, Recipe]]:
        from recipes.services.calc.payload_io import koppelingen_van

        knoop = self._knoop(recept.pk, ouder)
        if knoop is None:
            return list(koppelingen_van(recept))
        return [
            (k, self._recepten[k.child_recipe_id])
            for k in sorted(knoop.koppels, key=lambda k: k.display_order)
        ]

    def opgeslagen(
        self, recept: Recipe, ouder: int | None = None
    ) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
        """Zoals ``batch_vullen.opgeslagen_eigen_grammen`` en ``opgeslagen_koppelgewichten``."""
        from recipes.services.calc.batch_vullen import (
            opgeslagen_eigen_grammen,
            opgeslagen_koppelgewichten,
        )

        knoop = self._knoop(recept.pk, ouder)
        if knoop is None:
            return opgeslagen_eigen_grammen(recept), opgeslagen_koppelgewichten(recept)
        eigen = {
            r.regel_id: r.amount_grams
            for r in knoop.regels
            if r.input_mode != "pct" and r.amount_grams is not None and r.amount_grams > 0
        }
        kop = {
            k.child_recipe_id: k.amount_grams
            for k in knoop.koppels
            if k.amount_grams is not None and k.amount_grams > 0
        }
        return eigen, kop


def recept_in_stand(recept: Recipe, standen: Mapping[int, Stand]) -> Recipe:
    """*recept* met de velden van zijn stand (naam, aantal, stuk, verlies, batch; een kopie in
    het geheugen), zonder query; geen stand (of een die alleen onder een ouder geldt) = *recept*."""
    stand = standen.get(recept.pk)
    if stand is None or stand.alleen_onder is not None:
        return recept
    kopie: Recipe = copy.copy(recept)
    for veld, waarde in _knoop_uit_stand(stand).velden.items():
        setattr(kopie, veld, waarde)
    return kopie


# --- een snapshot als stand ---------------------------------------------------------------------


def _geldt(stand: Stand, ouder: int) -> bool:
    return stand.alleen_onder in (None, ouder)


def _als_wortel(standen: Mapping[int, Stand], kind_id: int, ouder: int) -> dict[int, Stand]:
    """De standen voor subrecept *kind_id* van *ouder* dat zelf als wortel wordt doorgerekend
    (het basisdeeg, ``basisdeeg_info``): zijn eigen stand als die onder *ouder* geldt."""
    uit = {pk: s for pk, s in standen.items() if s.alleen_onder is None}
    eigen = standen.get(kind_id)
    if eigen is not None and _geldt(eigen, ouder):
        uit[kind_id] = replace(eigen, alleen_onder=None)
    return uit


def _live_regels(recept: Recipe) -> dict[int, list[int]]:
    """Per ingrediënt de rij-ids van *recept* in de volgorde waarin ``schrijf_regels`` ze aan een
    gewenste regel geeft (display_order, pk)."""
    live: dict[int, list[int]] = {}
    for ing_id, pk in (
        RecipeIngredient.objects.filter(recipe_id=recept.pk)
        .order_by("display_order", "pk")
        .values_list("ingredient_id", "pk")
    ):
        live.setdefault(ing_id, []).append(pk)
    return live


def _snapshot_regels(
    snapshot: dict[str, Any], live: Mapping[int, list[int]] | None = None
) -> list[_Regel]:
    """De regels van *snapshot*. *live*: de rijen van nu (``_live_regels``); een regel die herstel
    op een bestaande rij zou zetten, houdt diens id (R14d: het scherm zet het getal bij de rij
    die het detail van de versie toont); een nieuwe regel krijgt een negatieve sleutel."""
    vrij = {ing: list(pks) for ing, pks in (live or {}).items()}
    uit: list[_Regel] = []
    for i, r in enumerate(snapshot["regels"]):
        rijen = vrij.get(r["ingredient_id"])
        pk: Any = rijen.pop(0) if rijen else ("snapshot", i)
        uit.append(
            _Regel(
                pk=pk,
                ingredient_id=r["ingredient_id"],
                percentage=_getal(r["percentage"]),
                amount_grams=_getal(r["amount_grams"]),
                is_flour=bool(r["is_flour"]),
                is_weekwater=bool(r.get("is_weekwater", False)),
                display_order=r["display_order"],
                input_mode=r.get("input_mode", "gram"),
                regel_id=pk if isinstance(pk, int) else -(i + 1),
            )
        )
    return uit


def _snapshot_koppels(snapshot: dict[str, Any]) -> list[_Koppel]:
    return [
        _Koppel(
            pk=("snapshot", i),
            child_recipe_id=k["child_recipe_id"],
            role=k["role"],
            rekenwijze=k.get("rekenwijze") or "",
            percentage=_getal(k["percentage"]),
            amount_grams=_getal(k["amount_grams"]),
            is_main_dough_ingredient=bool(k["is_main_dough_ingredient"]),
            display_order=k["display_order"],
        )
        for i, k in enumerate(snapshot["koppelingen"])
    ]


def _met_meel(kind_ids: Sequence[int], standen: Mapping[int, Stand], ouder: int) -> set[int]:
    """Welke subrecepten eigen meel hebben: uit hun stand, anders uit de tabellen."""
    uit = {
        pk
        for pk in kind_ids
        if pk in standen
        and _geldt(standen[pk], ouder)
        and any(r.is_flour for r in standen[pk].vorm.regels)
    }
    rest = [pk for pk in kind_ids if pk not in standen]
    if rest:
        uit |= set(
            RecipeIngredient.objects.filter(recipe_id__in=rest, is_flour=True).values_list(
                "recipe_id", flat=True
            )
        )
    return uit


def _rekenwijze(
    r: dict[str, Any], regels: list[_Regel], koppels: list[_Koppel], meel: set[int]
) -> tuple[str, list[_Koppel]]:
    """De rekenwijze van de snapshot, of (van vóór R6g, of leeg) ``bepaal`` op de rijen, zoals
    ``herstel._zet_rekenwijze``."""
    from recipes.services.calc.rekenwijze import Koppel, Regel, bepaal

    if r.get("rekenwijze"):
        return r["rekenwijze"], koppels
    uitkomst = bepaal(
        [Regel(x.percentage, x.amount_grams, x.is_flour) for x in regels],
        [Koppel(k.role, k.percentage, k.amount_grams, k.child_recipe_id in meel) for k in koppels],
    )
    return uitkomst.recept, [
        replace(k, rekenwijze=w) for k, w in zip(koppels, uitkomst.koppels, strict=True)
    ]


def _ouders(recept: Recipe, koppels: list[_Koppel]) -> dict[int, int]:
    """Per subrecept het aantal ouders zoals na herstel: de andere ouders plus dit recept."""
    if not koppels:
        return {}
    anderen = dict(
        RecipeComposition.objects.filter(child_recipe_id__in=[k.child_recipe_id for k in koppels])
        .exclude(parent_recipe_id=recept.pk)
        .values("child_recipe_id")
        .annotate(n=Count("parent_recipe_id", distinct=True))
        .values_list("child_recipe_id", "n")
    )
    return {k.child_recipe_id: anderen.get(k.child_recipe_id, 0) + 1 for k in koppels}


def stand_uit_snapshot(
    recept: Recipe,
    snapshot: dict[str, Any],
    *,
    alleen_onder: int | None = None,
    standen: Mapping[int, Stand] | None = None,
    regel_ids: bool = False,
) -> Stand | None:
    """De stand van *snapshot*: de vorm die herstel (R6g) zou wegzetten, zonder te schrijven.

    ``None``: de snapshot is de stand van nu (``zelfde_stand``); herstel schrijft dan niets (G8)
    en er wordt op de tabellen gerekend (geef het recept geen stand mee).

    ``standen``: de standen van de subrecepten (eerst opbouwen); een basisdeeg en de rekenwijze
    van een oude snapshot lezen het subrecept daaruit, anders uit de tabellen.

    ``regel_ids`` (R14d): een regel die herstel op een bestaande rij zou zetten, draagt in de
    uitkomst het id van die rij (één query), zoals het scherm de versie opent.

    Raises:
        ValueError: onbekend snapshotformaat (zoals ``herstel_snapshot``).
        NietEenduidig: het deeg is op de snapshotrijen niet eenduidig.
        ValidationError: iets van een andere bakkerij, of een verdwenen subrecept.
    """
    from recipes.services.calc.pas_toe.lezen import (
        basisdeeg_info,
        batch_uit_motor,
        rest_koppel,
        vorm_na_herstel,
        vorm_uit,
    )
    from recipes.services.recept_versie import FORMAAT, bouw_snapshot, zelfde_stand

    if snapshot.get("formaat") != FORMAAT:
        raise ValueError(f"Onbekend snapshotformaat: {snapshot.get('formaat')}")
    recept = Recipe.objects.select_related("tenant").get(pk=recept.pk, tenant_id=recept.tenant_id)
    if zelfde_stand(snapshot, bouw_snapshot(recept)):
        return None  # G8: herstel schrijft dan niets; er wordt op de tabellen gerekend
    r = snapshot["recept"]
    rondom = {pk: s for pk, s in (standen or {}).items() if pk != recept.pk}
    regels = _snapshot_regels(snapshot, _live_regels(recept) if regel_ids else None)
    koppels = _snapshot_koppels(snapshot)
    meel = _met_meel([k.child_recipe_id for k in koppels], rondom, recept.pk)
    rekenwijze, koppels = _rekenwijze(r, regels, koppels, meel)
    velden = {"name": r["name"], "rekenwijze": rekenwijze}
    velden |= {v: _getal(r[v]) if v in _GETALLEN else r[v] for v in _SNAPSHOTVELDEN if v in r}
    if "batch_g" in r:
        velden["batch_g"] = _getal(r["batch_g"])
    letterlijk = _Knoop(tuple(regels), tuple(koppels), _afgerond(velden))
    knopen = {pk: _knoop_uit_stand(s) for pk, s in rondom.items()}
    bron = Bron(recept.tenant_id, {**knopen, recept.pk: letterlijk})
    kop = bron.recept(recept, None)
    basis = rest_koppel(koppels)
    vorm = vorm_uit(
        kop,
        regels,
        koppels,
        ouders=_ouders(recept, koppels),
        basisdeeg=(
            basisdeeg_info(
                bron.kind(basis.child_recipe_id),
                _als_wortel(rondom, basis.child_recipe_id, recept.pk),
            )
            if basis is not None
            else None
        ),
    )
    zonder_batch = "batch_g" not in r
    uit = vorm_na_herstel(vorm, (lambda: batch_uit_motor(kop, bron)) if zonder_batch else None)
    if uit is None:
        raise NietEenduidig("Dit deeg is ook op de snapshot niet eenduidig.")
    if "final_weight" not in r:
        # Een snapshot van na R16g: het stuk volgt uit de batch, zoals bij herstel.
        from recipes.services.calc.pas_toe.stuk import stuk_volgt

        uit = stuk_volgt(uit)
    return Stand(uit, alleen_onder, naam=r["name"], bereidingstijd=r.get("prep_time_hours"))
