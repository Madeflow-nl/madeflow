"""Structuur-match (koppel-gewicht FASE 2): herken "geimporteerd recept = bestaand
recept + extra".

Read-only service. Vergelijkt een geimporteerde recept-boom recursief tegen de
tenant-recept-bomen en levert kandidaten met een zekerheids-score + een verschil-
overzicht ("hetzelfde deeg + extra"). GEEN auto-koppeling: de service adviseert
alleen; de mens beslist (C5/C6).

Hoe de match werkt
------------------
- **Normalisatie per laag**: elk ingredient als verhouding t.o.v. de EIGEN bloem
  (=100%), in procentpunten (pp). Een bloemloze laag (soaker) normaliseert tegen
  zijn totaal. Zo zijn pct- en gram-recepten en verschillende batchgroottes
  vergelijkbaar, en verschuift een extra component de hoofddeeg-verhouding niet.
- **Containment**: het geimporteerde recept matcht een bestaand recept als ÁLLE
  lagen van dat bestaande recept structureel terugkomen (bloem op zijn plek, genoeg
  ingredient-namen herkend); extra import-componenten (de Soaker) zijn toegestaan =
  "+ extra". Ontbreekt een vereiste laag, dan is het geen containment -> niet getoond.
- **Score** = `100 x dekking x (0,5 + 0,5 x strakheid)`:
  - *dekking* = aandeel van de bestaande-recept-ingredienten dat in de import binnen
    tolerantie (±`LAYER_TOLERANCE_PP`) terugkomt (de structurele ruggengraat);
  - *strakheid* = hoe dicht die verhoudingen op elkaar liggen (1,0 = exact, 0,0 op de
    tolerantie-rand), gedempt zodat kleine verschillen de score niet halveren.
  Een verhouding die buiten de tolerantie valt is geen match -> telt niet in de
  dekking en komt als `deviation` in de diff (laag + ingredient + import vs bestaand).

Tenant-isolatie: alleen `for_tenant` + `is_active`. De bestaande bomen worden in een
vast aantal gebatchte queries opgehaald (recepten + ingredienten + composities),
daarna volledig in geheugen vergeleken - geen query per recept of per laag.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_import.match import normalize_name

_D0 = Decimal("0")
_D1 = Decimal("1")
_D100 = Decimal("100")

# --- Tolerantie + drempels (named constants, fijn te tunen op de golden) ----------
# Strak: twee verhoudingen heten "gelijk" binnen 1 procentpunt. "Hetzelfde is hetzelfde";
# een groter verschil is een echt verschil en hoort als afwijking in het overzicht.
LAYER_TOLERANCE_PP = Decimal("1.0")
# Een bestaande laag heet structureel herkend als zijn bloem aanwezig is en minstens dit
# aandeel van zijn ingredient-namen terugkomt (laat een bijna-match nog toe, ook met een
# afwijkende waarde - die landt in de diff, niet in een gemiste laag).
LAYER_STRUCT_MIN = Decimal("0.6")
# Een geimporteerd subrecept geldt als de tegenhanger van een bestaand subrecept bij
# minstens deze ingredient-naam-overlap (plus bloem-aansluiting).
CHILD_OVERLAP_MIN = Decimal("0.5")
# Onder deze score tonen we niets (te zwakke gelijkenis).
SHOW_THRESHOLD = 70
# Minimaal aantal gematchte lagen om te tonen (1 = ook een enkel-laags recept mag).
MIN_SHARED_LAYERS = 1


# --- Publieke output ---------------------------------------------------------------
@dataclass(frozen=True)
class LayerDeviation:
    """Eén afwijkende verhouding: laag + ingredient + import-waarde vs bestaand-waarde (pp)."""

    layer: str
    ingredient: str
    import_pp: float
    existing_pp: float


@dataclass(frozen=True)
class MatchDiff:
    """Gestructureerd verschil-overzicht zodat de frontend niet zelf hoeft te diffen."""

    matched_layers: tuple[str, ...]
    extra_components: tuple[str, ...]
    deviations: tuple[LayerDeviation, ...]


@dataclass(frozen=True)
class StructureMatch:
    """Eén kandidaat: een bestaand recept dat de import "+ extra" bevat."""

    recipe_id: int
    recipe_name: str
    score: int
    diff: MatchDiff


@dataclass(frozen=True)
class DoughTakeover:
    """Het volle "neem deeg over"-contract voor een containment-match.

    - `basisdeeg_target`: het bestaande root-recept-id dat als basisdeeg dient (de
      hoofddeeg-match die de oude `dough_links` juist weggooide). `None` = geen
      containment, niets koppelen (fail-closed).
    - `covered_subs`: genormaliseerde import-SUBnaam -> bestaand subrecept-id. De
      sublagen (voordeeg/desem) die het basisdeeg al dekt; confirm dropt ze i.p.v. te
      dupliceren (anti-dubbeltel).
    - `extras`: de import-componenten die het basisdeeg NIET dekt (de Soaker); die
      blijven als echte toevoeging bestaan.
    """

    basisdeeg_target: int | None
    covered_subs: dict[str, int]
    extras: tuple[str, ...]


# --- Genormaliseerde boom (intern) -------------------------------------------------
@dataclass(frozen=True)
class _TreeNode:
    """Een genormaliseerde recept/laag-knoop. `ratios`: (genormaliseerde ingredient-naam
    -> verhouding in pp, eigen bloem=100). C5 behandelt dit als ondoorzichtig."""

    name: str
    role: str
    ratios: tuple[tuple[str, Decimal], ...]
    flour_names: frozenset[str]
    children: tuple[_TreeNode, ...]
    recipe_id: int | None = None


def _ratios(
    items: list[tuple[str, Decimal, bool]],
) -> tuple[tuple[tuple[str, Decimal], ...], frozenset[str]]:
    """(naam, waarde, is_flour) -> verhoudingen t.o.v. eigen bloem=100 (anders totaal=100)."""
    merged: dict[str, Decimal] = defaultdict(Decimal)
    flour_names: set[str] = set()
    for name, value, is_flour in items:
        if not name or value is None:
            continue
        merged[name] += value
        if is_flour:
            flour_names.add(name)
    flour_basis = sum((merged[n] for n in flour_names), _D0)
    basis = flour_basis if flour_basis > _D0 else sum(merged.values(), _D0)
    if basis <= _D0:
        return (), frozenset()
    ratios = tuple(sorted((name, (value / basis * _D100)) for name, value in merged.items()))
    return ratios, frozenset(flour_names)


def _import_node(
    recipe_dict: dict[str, Any],
    role: str,
    children_by_name: dict[str, dict[str, Any]],
    visited: frozenset[str],
) -> _TreeNode:
    """Bouw een genormaliseerde knoop uit een raw_parse-recept/-component."""
    items: list[tuple[str, Decimal, bool]] = []
    for ing in recipe_dict.get("ingredients", []):
        if ing.get("is_sub_component"):
            continue  # ref-rij naar een component telt niet als eigen ingredient
        value = _to_decimal(ing.get("amount_grams"))
        if value is None:
            value = _to_decimal(ing.get("percentage"))
        if value is None:
            continue
        items.append(
            (normalize_name(str(ing.get("ingredient_name", ""))), value, bool(ing.get("is_flour")))
        )
    ratios, flour_names = _ratios(items)

    children: list[_TreeNode] = []
    for link in recipe_dict.get("components", []):
        cname = link.get("child_name")
        if not cname or cname in visited:
            continue
        child = children_by_name.get(cname)
        if child is None:
            continue
        children.append(
            _import_node(
                child, link.get("role") or "voorbereiding", children_by_name, visited | {cname}
            )
        )
    return _TreeNode(
        name=str(recipe_dict.get("name", "")),
        role=role,
        ratios=ratios,
        flour_names=flour_names,
        children=tuple(children),
    )


def _recipe_node(
    recipe_id: int,
    role: str,
    name_by_id: dict[int, str],
    ings_by_recipe: dict[int, list[Any]],
    comps_by_parent: dict[int, list[Any]],
    visited: frozenset[int],
) -> _TreeNode:
    """Bouw een genormaliseerde knoop uit een bestaand recept (prefetched dicts, geen query)."""
    items: list[tuple[str, Decimal, bool]] = []
    for ing in ings_by_recipe.get(recipe_id, []):
        value = ing["percentage"]
        if value is None:
            value = ing["amount_grams"]
        if value is None:
            continue
        items.append(
            (normalize_name(str(ing["ingredient__name"])), Decimal(value), bool(ing["is_flour"]))
        )
    ratios, flour_names = _ratios(items)

    nv = visited | {recipe_id}
    children: list[_TreeNode] = []
    for comp in comps_by_parent.get(recipe_id, []):
        child_id = comp["child_recipe_id"]
        if child_id in nv or child_id not in name_by_id:
            continue
        children.append(
            _recipe_node(child_id, comp["role"], name_by_id, ings_by_recipe, comps_by_parent, nv)
        )
    return _TreeNode(
        name=name_by_id[recipe_id],
        role=role,
        ratios=ratios,
        flour_names=flour_names,
        children=tuple(children),
        recipe_id=recipe_id,
    )


def existing_trees_for_tenant(
    tenant: Any, recipes: list[dict[str, Any]] | None = None
) -> list[_TreeNode]:
    """De genormaliseerde bomen van alle actieve tenant-recepten, in een vast aantal
    gebatchte queries (recepten + ingredienten + composities). Tenant-gescopt.

    ``recipes`` (optioneel): een al opgehaalde ``{"id", "name"}``-lijst met dezelfde
    ``is_active``-selectie; meegeven vermijdt een tweede identieke recepten-query wanneer
    de caller die lijst al heeft (``build_review``)."""
    if recipes is None:
        recipes = list(
            Recipe.objects.for_tenant(tenant).filter(is_active=True).values("id", "name")
        )
    ids = [r["id"] for r in recipes]
    if not ids:
        return []
    name_by_id = {r["id"]: r["name"] for r in recipes}

    ings_by_recipe: dict[int, list[Any]] = defaultdict(list)
    for ing in RecipeIngredient.objects.filter(recipe_id__in=ids).values(
        "recipe_id", "ingredient__name", "percentage", "amount_grams", "is_flour"
    ):
        ings_by_recipe[ing["recipe_id"]].append(ing)

    comps_by_parent: dict[int, list[Any]] = defaultdict(list)
    for comp in (
        RecipeComposition.objects.filter(parent_recipe_id__in=ids)
        .order_by("display_order")
        .values("parent_recipe_id", "child_recipe_id", "role")
    ):
        comps_by_parent[comp["parent_recipe_id"]].append(comp)

    return [
        _recipe_node(rid, "", name_by_id, ings_by_recipe, comps_by_parent, frozenset())
        for rid in ids
    ]


# --- Matching ----------------------------------------------------------------------
@dataclass
class _Acc:
    """Accumulator tijdens het uitlijnen van twee bomen."""

    total: int = 0
    onratio: int = 0
    tightness: Decimal = _D0
    matched_layers: list[str] = field(default_factory=list)
    deviations: list[LayerDeviation] = field(default_factory=list)
    matched_import: set[int] = field(default_factory=set)
    containment: bool = True


def _best_counterpart(exi_child: _TreeNode, candidates: list[_TreeNode]) -> _TreeNode | None:
    """De import-laag die het best bij een bestaande sub-laag past: bloem moet aansluiten
    en de ingredient-naam-overlap moet boven de drempel liggen. Sterkste overlap wint."""
    exi_names = {n for n, _ in exi_child.ratios}
    if not exi_names:
        return None
    best: _TreeNode | None = None
    best_overlap = _D0
    for cand in candidates:
        cand_names = {n for n, _ in cand.ratios}
        if not exi_child.flour_names <= cand_names:
            continue
        overlap = Decimal(len(exi_names & cand_names)) / Decimal(len(exi_names))
        if overlap > best_overlap:
            best_overlap, best = overlap, cand
    return best if best is not None and best_overlap >= CHILD_OVERLAP_MIN else None


def _align(
    imp: _TreeNode,
    exi: _TreeNode,
    acc: _Acc,
    pairs: list[tuple[_TreeNode, _TreeNode]] | None = None,
) -> None:
    """Lijn een bestaande laag (exi) uit op de import-laag (imp); vul de accumulator.
    Zet `containment=False` zodra een vereiste laag structureel ontbreekt. Als `pairs`
    is meegegeven, wordt elk gematcht (import-laag, bestaand-laag)-paar erin opgeslagen
    (voor de 'neem deeg over'-koppeling)."""
    imp_ratios = dict(imp.ratios)
    present = [name for name, _ in exi.ratios if name in imp_ratios]
    struct_frac = Decimal(len(present)) / Decimal(len(exi.ratios)) if exi.ratios else _D0
    flour_ok = exi.flour_names <= set(imp_ratios)
    if not exi.ratios or not flour_ok or struct_frac < LAYER_STRUCT_MIN:
        acc.containment = False
        return

    acc.matched_layers.append(exi.name)
    acc.matched_import.add(id(imp))
    if pairs is not None:
        pairs.append((imp, exi))
    for name, exi_pp in exi.ratios:
        acc.total += 1
        if name not in imp_ratios:
            continue  # ontbrekend ingredient drukt de dekking
        delta = abs(imp_ratios[name] - exi_pp)
        if delta <= LAYER_TOLERANCE_PP:
            acc.onratio += 1
            acc.tightness += _D1 - delta / LAYER_TOLERANCE_PP
        else:
            acc.deviations.append(
                LayerDeviation(
                    layer=exi.name,
                    ingredient=name,
                    import_pp=float(imp_ratios[name]),
                    existing_pp=float(exi_pp),
                )
            )

    remaining = list(imp.children)
    for exi_child in exi.children:
        counterpart = _best_counterpart(exi_child, remaining)
        if counterpart is None:
            acc.containment = False
            return
        remaining.remove(counterpart)
        _align(counterpart, exi_child, acc, pairs)


def _descendants(node: _TreeNode) -> list[_TreeNode]:
    out: list[_TreeNode] = []
    for child in node.children:
        out.append(child)
        out.extend(_descendants(child))
    return out


def _compare(imp: _TreeNode, exi: _TreeNode) -> StructureMatch | None:
    """Vergelijk een import-boom met één bestaande boom; None als het geen (sterke genoeg)
    containment-match is."""
    acc = _Acc()
    _align(imp, exi, acc)
    if not acc.containment or len(acc.matched_layers) < MIN_SHARED_LAYERS or acc.total == 0:
        return None

    dekking = Decimal(acc.onratio) / Decimal(acc.total)
    strakheid = (acc.tightness / Decimal(acc.onratio)) if acc.onratio else _D0
    score = int(
        (_D100 * dekking * (Decimal("0.5") + Decimal("0.5") * strakheid)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    if score < SHOW_THRESHOLD:
        return None

    extras = tuple(n.name for n in _descendants(imp) if id(n) not in acc.matched_import)
    return StructureMatch(
        recipe_id=exi.recipe_id if exi.recipe_id is not None else 0,
        recipe_name=exi.name,
        score=score,
        diff=MatchDiff(
            matched_layers=tuple(acc.matched_layers),
            extra_components=extras,
            deviations=tuple(acc.deviations),
        ),
    )


def match_against(
    recipe_dict: dict[str, Any],
    children_by_name: dict[str, dict[str, Any]],
    existing_trees: list[_TreeNode],
) -> list[StructureMatch]:
    """Pure in-geheugen match van één geimporteerd recept tegen vooraf-gebouwde bestaande
    bomen (zodat C5 de bomen één keer kan ophalen en hergebruiken). Score aflopend."""
    imp = _import_node(recipe_dict, "", children_by_name, frozenset())
    matches = [m for exi in existing_trees if (m := _compare(imp, exi)) is not None]
    matches.sort(key=lambda m: m.score, reverse=True)
    return matches


def find_structure_matches(
    tenant: Any, recipe_dict: dict[str, Any], children_by_name: dict[str, dict[str, Any]]
) -> list[StructureMatch]:
    """Gemak: haal de bestaande bomen op (tenant-gescopt, gebatcht) en match."""
    return match_against(recipe_dict, children_by_name, existing_trees_for_tenant(tenant))


def dough_links(
    recipe_dict: dict[str, Any],
    children_by_name: dict[str, dict[str, Any]],
    existing_tree: _TreeNode,
) -> DoughTakeover:
    """Voor "neem deeg over": geef het volle contract terug zodat de import een
    basisdeeg-koppeling kan maken i.p.v. het deeg te dupliceren.

    De hoofddeeg-root-match (`existing_tree.recipe_id`) is de basisdeeg-target; de
    gedeelde sublagen (voordeeg/desem) zijn `covered_subs`; de ongedekte
    import-componenten (de Soaker) zijn `extras`. Alle drie komen uit het ene
    `_align`-resultaat (de root-pair, de overige pairs, en de niet-gematchte
    descendants) - niets wordt opnieuw afgeleid. Fail-closed: geen containment ->
    `basisdeeg_target=None`, niets koppelen. Puur en tenant-veilig (de bomen zijn al
    tenant-gescopt opgehaald)."""
    imp = _import_node(recipe_dict, "", children_by_name, frozenset())
    acc = _Acc()
    pairs: list[tuple[_TreeNode, _TreeNode]] = []
    _align(imp, existing_tree, acc, pairs)
    if not acc.containment:
        return DoughTakeover(basisdeeg_target=None, covered_subs={}, extras=())
    basisdeeg_target = next(
        (exi.recipe_id for imp_node, exi in pairs if imp_node is imp and exi.recipe_id is not None),
        None,
    )
    covered_subs = {
        normalize_name(imp_node.name): exi.recipe_id
        for imp_node, exi in pairs
        if imp_node is not imp and exi.recipe_id is not None
    }
    extras = tuple(n.name for n in _descendants(imp) if id(n) not in acc.matched_import)
    return DoughTakeover(
        basisdeeg_target=basisdeeg_target, covered_subs=covered_subs, extras=extras
    )


def tree_by_recipe_id(existing_trees: list[_TreeNode], recipe_id: int) -> _TreeNode | None:
    """De bestaande boom met dit root-recept-id (of None)."""
    return next((t for t in existing_trees if t.recipe_id == recipe_id), None)


def _to_decimal(value: Any) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None
