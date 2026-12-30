"""Review-service: lees + bewerk het geparste resultaat in `RecipeImport.raw_parse`.

Alle mutaties op `raw_parse` leven hier (de view blijft dun). De bewerkingen zijn
al gevalideerd aan de serializer-buitendeur; deze laag past ze toe en houdt de
sanity-vlaggen consistent. Verzint nooit ingredienten voor een ongedefinieerde
child (T6): die krijgt via een vlag-resolutie alleen de gekozen route opgeslagen.
"""

from __future__ import annotations

from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe
from recipes.models_import import RecipeImport
from recipes.services.recipe_import import (
    basisdeeg_takeover,
    review_calc,
    review_match,
    structure_match,
)
from recipes.services.recipe_import.confirm import _reachable_components
from recipes.services.recipe_import.convention_match import propose_convention
from recipes.services.recipe_import.match import normalize_name, run_sanity_checks
from recipes.services.recipe_import.review_build import (
    _build_tree,
    _enrich_children,
    _structure_suggestion,
)
from recipes.services.recipe_import.schema import ComponentLink, ParsedIngredient, ParsedRecipe

_SANITY_KINDS = ("flour_sum", "total_mismatch", "geen_bloem")
# De velden die `ParsedIngredient` kent; review-eigen extra's (bv. `is_soak` uit een
# mark_soak) horen NIET in de dataclass en worden gestript voor de sanity-herberekening.
_PARSED_INGREDIENT_FIELDS = frozenset(
    {
        "ingredient_name",
        "percentage",
        "amount_grams",
        "unit",
        "is_flour",
        "role",
        "source_text",
        "confidence",
    }
)


class ReviewEditError(Exception):
    """Een bewerking verwees naar een niet-bestaande index."""


def build_review(recipe_import: RecipeImport) -> dict[str, Any]:
    """Stel de review-weergave samen: recepten (met naam-conflict) + childs + vlaggen.

    Zekerheid-eerst (COMMIT_8a): elk recept krijgt een `flagged`-bool (naam-conflict of een
    eigen sanity/conventie-vlag) en de te-controleren recepten staan bovenaan, zodat de
    mens eerst naar het onzekere kijkt. De sortering is stabiel binnen elke groep.
    """
    raw = recipe_import.raw_parse or {}
    # Bestaande tenant-recepten (1 query): voedt de naam-conflict-vlag, de match-voorstellen
    # en de koppel-picker (COMMIT_5).
    existing_recipes = _existing_recipes(recipe_import)
    existing_by_norm = {normalize_name(r["name"]): r for r in existing_recipes}
    # De naam-conflict-grendel toetst op ALLE recepten (óók gearchiveerd), want de DB unique_together
    # telt die mee (voordeur = achterdeur); `existing_by_norm` blijft active-only voor de match-picker.
    existing_norms_all = _existing_recipe_norms_all(recipe_import)
    # De ingredienten per bestaand recept (één gebatchte query, leeg = geen query): voedt de
    # inhoud-toets bij een naam-match én de "waar lijkt dit op"-weergave, zodat de bakker niet
    # blind op een naam koppelt.
    existing_ings_by_id = review_match.existing_recipe_ingredients(existing_recipes)
    # Structuur-bomen van de bestaande recepten, één keer gebatcht (recepten + ingredienten +
    # composities). Voedt de structuur-suggestie "dit lijkt op <recept> + extra" (FASE 2).
    # Hergebruik de al opgehaalde active-recepten-lijst (geen tweede identieke query).
    structure_trees = structure_match.existing_trees_for_tenant(
        recipe_import.tenant,
        recipes=[{"id": r["recipe_id"], "name": r["name"]} for r in existing_recipes],
    )
    flagged_subjects = {f.get("subject") for f in raw.get("flags", [])}
    # De childs (voordegen) leven apart in raw["components"]; per naam aanreiken zodat de
    # calc-adapter de child-bloem mee kan oprollen. Puur, geen query (pre-create).
    children_by_name = {c["name"]: c for c in raw.get("components", []) if c.get("name")}
    # ... en per genormaliseerde naam, om een gededupte child (raw["children"]) aan zijn
    # opbouw-component te koppelen voor het uitklappen (COMMIT_4).
    components_by_norm = {
        normalize_name(c["name"]): c for c in raw.get("components", []) if c.get("name")
    }
    # Verrijk de childs één keer; de per-recept opbouw-boom (COMMIT_3) hangt eronder.
    enriched = _enrich_children(
        raw,
        components_by_norm,
        children_by_name,
        existing_by_norm,
        existing_ings_by_id,
        existing_norms_all,
    )
    # Reeds gekozen koppelingen (genormaliseerde naam -> recept-id): een gekoppelde knoop
    # botst niet meer (confirm wijst naar het bestaande recept). Eén keer ophalen.
    links = raw.get("links") or {}
    components = raw.get("components", [])
    reached: set[str] = set()
    recipes = []
    for idx, recipe in enumerate(raw.get("recipes", [])):
        # Al bevestigd in een eerdere ronde (stranding-fix): klaar, niet meer tonen in de lijst.
        if recipe.get("confirmed_recipe_id"):
            continue
        name = recipe.get("name", "")
        name_conflict = normalize_name(name) in existing_norms_all
        # Conflict-grendel (COMMIT_2): naast het eigen naamconflict telt elk BEREIKBAAR
        # component met een onopgelost conflict mee - dat is precies wat confirm post-hoc
        # zou blokkeren. `_reachable_components` is dezelfde (exacte) selectie die confirm
        # bij accept van dit recept aanmaakt; de collision-test gaat via normalize (superset
        # van confirm's strip/lower-blok, dus fail-closed).
        conflict_names = [
            node.get("name", "")
            for node in (recipe, *_reachable_components([recipe], components))
            if _unresolved_node_conflict(node, existing_norms_all, links)
        ]
        unresolved_conflict = bool(conflict_names)
        # Her-vlag (Q2): een schoon recept dat een conflicterende component bereikt hoort in
        # "Te controleren", zodat de mens het conflict in de boom ziet vóór bevestigen.
        flagged = any([name_conflict, name in flagged_subjects, unresolved_conflict])
        # De geneste opbouw-boom (voordegen + grandchildren) van DIT recept (nesting-COMMIT_3).
        tree = _build_tree(recipe, enriched, components_by_norm)
        reached.update(node["tree_key"] for node in tree)
        # `_index` = de positie in raw_parse; de confirm/edit-endpoints werken op DIE
        # index, dus die moet de sortering hieronder overleven (niet de lijst-positie).
        recipes.append(
            {
                **recipe,
                "name_conflict": name_conflict,
                # Single-source voor de frontend-grendel (Q1): is dit recept (incl. bereikbare
                # componenten) nog geblokkeerd? + de namen voor de teller/uitleg.
                "unresolved_conflict": unresolved_conflict,
                "conflict_names": conflict_names,
                "flagged": flagged,
                "_index": idx,
                "hydration": _hydration_view(recipe),
                # Consistente reken-waarden uit de pure gram-engine (COMMIT_1): per-regel
                # grammen/%, totale bloem, voordeeg-%. Fundament voor de %<->gram-koppeling.
                "calc": review_calc.compute(recipe, children_by_name),
                "tree": tree,
                # Match-voorstel (COMMIT_5): bestaat dit recept al (exact-genormaliseerd)?
                # De mens beslist (koppelen/hernoemen); nooit auto.
                "match_suggestion": existing_by_norm.get(normalize_name(name)),
                # Structuur-suggestie (FASE 2): lijkt dit recept op een bestaand recept +
                # extra (recursief, alle lagen)? Apart van match_suggestion; nooit auto.
                "structure_suggestion": _structure_suggestion(
                    recipe, children_by_name, structure_trees, normalize_name(name)
                ),
            }
        )
    recipes.sort(key=lambda r: 0 if r["flagged"] else 1)
    proposal = propose_convention(recipe_import)
    return {
        "import_id": recipe_import.pk,
        "status": recipe_import.status,
        "recipes": recipes,
        "components": raw.get("components", []),
        # Orphans: gededupte childs die geen enkel recept aanroept (zelden) - blijven zichtbaar
        # in een losse sectie zodat er niets stil verdwijnt.
        "children": [enriched[norm] for norm in enriched if norm not in reached],
        "flags": raw.get("flags", []),
        # Conventie-voorstel (kennisbank-COMMIT_7): de mens beslist, geen auto-toepassing.
        "convention_proposal": asdict(proposal) if proposal is not None else None,
        # Kandidaat-recepten voor de koppel-picker (COMMIT_5): tenant-gescopt, id + naam.
        "candidates": existing_recipes,
        # Bestaande ingredient-namen voor de naam-suggestie-datalist: de bakker kiest een
        # bestaande i.p.v. een variant te typen (geen dubbel ingredient bij bevestigen).
        "ingredient_candidates": _existing_ingredient_names(recipe_import),
    }


# Acties die als parse-correctie tellen (COMMIT_8c, noord-ster): de parse zat mis - een
# veld-/structuur-correctie op hoofdrecept OF subrecept. mark_soak/resolve_* tellen NIET
# (een bakkers-keuze of vlag-afhandeling, geen parse-fout).
_CORRECTION_ACTIONS = frozenset(
    {
        "edit_ingredient",
        "edit_component_ingredient",
        "move_under",
        "group_to_component",
        "group_component_to_subrecipe",
        "delete_ingredients",
        "delete_component_ingredients",
        "delete_child",
    }
)


def apply_edit(recipe_import: RecipeImport, data: dict[str, Any]) -> None:
    """Pas een gevalideerde bewerking toe op raw_parse en schrijf terug.

    De `action` is al door de serializer-buitendeur op de toegestane set beperkt; hier dispatchen
    we naar de bijbehorende mutatie-functie en tellen we de correctie-graad bij."""
    raw = recipe_import.raw_parse or {}
    action = data["action"]
    handlers = {
        "edit_ingredient": _edit_ingredient,
        "edit_component_ingredient": _edit_component_ingredient,
        "mark_component_soak": _mark_component_soak,
        "group_component_to_subrecipe": _group_component_to_subrecipe,
        "delete_component_ingredients": _delete_component_ingredients,
        "resolve_flag": _resolve_flag,
        # resolve_conflict heeft de tenant-context nodig (rename-collision-check), nu hernoemen
        # voor elk recept open staat (niet enkel bij een conflict).
        "resolve_conflict": lambda raw, data: _resolve_conflict(recipe_import, raw, data),
        # resolve_component_conflict heeft de tenant-context nodig (rename-collision-check).
        "resolve_component_conflict": lambda raw, data: _resolve_component_conflict(
            recipe_import, raw, data
        ),
        "mark_soak": _mark_soak,
        # link_existing heeft de tenant-context nodig (fail-closed eigendomscheck).
        "link_existing": lambda raw, data: _link_existing(recipe_import, raw, data),
        # take_over_dough heeft de tenant-context nodig (structuur-bomen + eigendomscheck).
        "take_over_dough": lambda raw, data: _take_over_dough(recipe_import, raw, data),
        "move_under": _move_under,
        "group_to_component": _group_to_component,
        "delete_ingredients": _delete_ingredients,
        "delete_child": _delete_child,
        # Bakkers-bevestiging (batch-opbrengst COMMIT_7), geen parse-correctie -
        # bewust niet in _CORRECTION_ACTIONS (zelfde categorie als mark_soak).
        "set_opbrengst": _set_opbrengst,
    }
    handlers[action](raw, data)
    fields = ["raw_parse"]
    if action in _CORRECTION_ACTIONS:
        recipe_import.correction_count = (recipe_import.correction_count or 0) + 1
        fields.append("correction_count")
    recipe_import.raw_parse = raw
    recipe_import.save(update_fields=fields)  # audit: tussentijdse review-edit


def _unresolved_node_conflict(
    node: dict[str, Any],
    existing_norms_all: set[str],
    links: dict[str, Any],
) -> bool:
    """Heeft deze knoop (hoofdrecept of component) een ONOPGELOST naamconflict?

    Spiegelt de post-hoc blokkade van confirm (`_confirm_node`): een knoop wordt straks
    geblokkeerd als hij niet aan een bestaand recept gekoppeld is (`links`), geen
    `conflict_resolution` droeg, en zijn naam al als tenant-recept bestaat. De collision-test
    gaat via `normalize_name` tegen ALLE tenant-recepten (`existing_norms_all`, óók gearchiveerd) -
    een superset van confirm's strip/lower-test op dezelfde (niet-gefilterde) recepten, dus
    fail-closed: de grendel mist nooit een conflict dat confirm zou blokkeren, ook niet als de
    naam alleen door een gearchiveerd recept bezet is. Hier ligt de single-source-waarheid voor
    de frontend-grendel (geen JS-duplicaat).
    """
    norm = normalize_name(node.get("name", ""))
    if norm in links or node.get("conflict_resolution"):
        return False
    return norm in existing_norms_all


def _existing_recipes(recipe_import: RecipeImport) -> list[dict[str, Any]]:
    """Bestaande tenant-recepten (id + naam) - voor de naam-conflict-check, de
    match-voorstellen en de koppel-picker (COMMIT_5). Eén tenant-gescopte query.

    Alleen ACTIEVE recepten (`is_active=True`): een gearchiveerd recept mag nooit als
    "bestaat al" of in de koppel-picker opduiken - dan zou je moeten kiezen uit iets dat
    je bewust hebt weggelegd, met het risico je import aan een dood recept te koppelen.
    Spiegelt `structure_match.existing_trees_for_tenant`, dat al op `is_active=True` filtert."""
    return [
        {"recipe_id": pk, "name": name}
        for pk, name in Recipe.objects.for_tenant(recipe_import.tenant)
        .filter(is_active=True)
        .values_list("id", "name")
    ]


def _existing_recipe_norms_all(recipe_import: RecipeImport) -> set[str]:
    """Genormaliseerde namen van ALLE tenant-recepten, óók gearchiveerde (geen `is_active`-filter).

    De naam-conflict-grendel toetst hierop (niet op de active-only set van `_existing_recipes`): de
    DB dwingt `unique_together (tenant, name)` af ongeacht `is_active`, dus confirm blokkeert een
    import met een naam die alleen een gearchiveerd recept bezet. Voordeur = achterdeur."""
    return {
        normalize_name(name)
        for name in Recipe.objects.for_tenant(recipe_import.tenant).values_list("name", flat=True)
    }


def _existing_ingredient_names(recipe_import: RecipeImport) -> list[str]:
    """Bestaande tenant-ingredient-namen (één query) voor de naam-suggestie-datalist in de
    review-UI: de bakker kiest een bestaande naam i.p.v. een variant te typen. Samen met de
    hoofdletter-ongevoelige match in recipe_create voorkomt dit dubbele ingredienten."""
    return list(
        Ingredient.objects.filter(tenant=recipe_import.tenant, is_active=True)
        .order_by("name")
        .values_list("name", flat=True)
    )


def _link_existing(recipe_import: RecipeImport, raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Koppel een child aan een BESTAAND tenant-recept (COMMIT_5): sla de keuze op in
    raw["links"] (genormaliseerde child-naam -> recept-id) zodat confirm naar dat recept
    wijst i.p.v. een dubbele aan te maken. Fail-closed vangnet (ADR-0002): alleen een eigen
    recept mag gekoppeld worden - cross-tenant id's worden geweigerd."""
    recipe_id = data["existing_recipe_id"]
    if not Recipe.objects.for_tenant(recipe_import.tenant).filter(pk=recipe_id).exists():
        raise ReviewEditError("Onbekend recept om aan te koppelen.")
    raw.setdefault("links", {})[normalize_name(data["child_name"])] = recipe_id


def _take_over_dough(
    recipe_import: RecipeImport, raw: dict[str, Any], data: dict[str, Any]
) -> None:
    """Neem het deeg over van een bestaand recept (FASE 2): koppel de GEDEELDE sublagen
    (voordeeg, desem, ...) aan de overeenkomstige sublagen van dat bestaande recept in
    raw["links"], zodat confirm ze niet dupliceert en de gewichten behoudt (C2). De extra
    componenten (soaker) blijven nieuw; het recept zelf blijft het nieuwe hoofddeeg.

    Fail-closed vangnet (ADR-0002): de structuur-bomen zijn tenant-gescopt, dus een
    cross-tenant of onbekend recept-id valt buiten de bomen -> nette fout, niets gekoppeld.
    Onvoldoende gelijkenis (geen containment) -> geweigerd, raw_parse onaangeroerd."""
    recipe = _recipe_at(raw, data["recipe_index"])
    trees = structure_match.existing_trees_for_tenant(recipe_import.tenant)
    target = structure_match.tree_by_recipe_id(trees, data["existing_recipe_id"])
    if target is None:
        raise ReviewEditError("Onbekend recept om het deeg van over te nemen.")
    children_by_name = {c["name"]: c for c in raw.get("components", []) if c.get("name")}
    takeover = structure_match.dough_links(recipe, children_by_name, target)
    # Guard op de gedekte sublagen: een lege set betekent geen echte deeg-overlap (ook
    # een degenererende root-match zonder gedeelde subrecepten valt hier weg) -> nette
    # fout, raw_parse onaangeroerd. Behoudt het bestaande fail-closed gedrag.
    if not takeover.covered_subs:
        raise ReviewEditError(
            "Dit recept lijkt niet genoeg op het gekozen recept om het deeg over te nemen."
        )
    raw.setdefault("links", {}).update(takeover.covered_subs)
    # COMMIT_3: sla óók de basisdeeg-target (+ covered/extras) op zodat confirm (C4) een
    # basisdeeg-wrapper kan bouwen i.p.v. een dubbel deeg. Name-keyed, net als `links`.
    payload = basisdeeg_takeover.build_payload(takeover)
    if payload is not None:
        recipe_norm = normalize_name(str(recipe.get("name", "")))
        raw.setdefault(basisdeeg_takeover.RAW_KEY, {})[recipe_norm] = payload


def _move_under(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Zet een knoop onder een andere ouder (nesting-COMMIT_4): re-parent in de naam-graaf.

    De knoop is óf een bestaande component, óf een platte `leaven`-ingredient die hier naar
    een component wordt **gepromoveerd** (de bug-vorm: een desem die plat aan het hoofddeeg
    hing). De `ComponentLink` verhuist van z'n huidige ouder(s) naar de nieuwe ouder (een
    recept = top-level/los aan het hoofddeeg, of een component = genest). **Fail-closed**:
    onbekende ouder/knoop -> error; een cyclus (de nieuwe ouder is een nakomeling van de
    knoop, of de knoop zelf) wordt geweigerd zónder `raw_parse` te muteren.
    """
    child_norm = normalize_name(data["child_name"])
    parent_norm = normalize_name(data["new_parent_name"])
    if child_norm == parent_norm:
        raise ReviewEditError("Een knoop kan niet onder zichzelf.")
    parent_node = _find_node(raw, parent_norm)
    if parent_node is None:
        raise ReviewEditError("Onbekende doel-ouder voor 'verplaats onder'.")

    components = raw.setdefault("components", [])
    child_component = next(
        (c for c in components if normalize_name(c.get("name", "")) == child_norm), None
    )
    if child_component is not None:
        # Cyclus-guard (fail-closed): de nieuwe ouder mag geen nakomeling van de knoop zijn
        # (spiegelt recipe_create._check_descendants, maar op de naam-graaf). Check VÓÓR
        # muteren, zodat een geweigerde verplaatsing raw_parse ongemoeid laat.
        if _is_descendant(raw, child_norm, parent_norm):
            raise ReviewEditError("Kan een knoop niet onder een eigen sub-recept zetten (cyclus).")
        child_link_name = child_component["name"]
    else:
        promoted = _promote_ingredient(raw, child_norm)
        if promoted is None:
            raise ReviewEditError("Onbekende knoop om te verplaatsen.")
        child_link_name = promoted["name"]

    # Verwijder de knoop bij elke huidige ouder en koppel 'm onder de nieuwe ouder.
    for node in [*raw.get("recipes", []), *components]:
        node["components"] = [
            link
            for link in node.get("components", [])
            if normalize_name(link.get("child_name", "")) != child_norm
        ]
    parent_node.setdefault("components", []).append(
        {"child_name": child_link_name, "role": "voorbereiding"}
    )


def _find_node(raw: dict[str, Any], norm: str) -> dict[str, Any] | None:
    """Vind het recept of de component met deze genormaliseerde naam (de link-houder).

    Recepten eerst (een recept-naam wint), dan de componenten-pool."""
    nodes: list[dict[str, Any]] = [*raw.get("recipes", []), *raw.get("components", [])]
    for node in nodes:
        if normalize_name(node.get("name", "")) == norm:
            return node
    return None


def _register_component(
    raw: dict[str, Any],
    name: str,
    ingredients: list[dict[str, Any]],
    *,
    referencing: str | None = None,
    confidence: str = "hoog",
    role: str = ComponentRole.VOORBEREIDING,
) -> dict[str, Any]:
    """Registreer een nieuw subrecept-component in BEIDE lijsten: `raw["components"]` (de
    inhoud) en `raw["children"]` (de boom-index). Eén plek, zodat een component nooit alleen
    in `components` belandt en daardoor onzichtbaar blijft in de OPBOUW-boom (Tripwire
    2026-06-18: `_enrich_children` leest enkel `raw["children"]`). Retourneert het
    component-dict. `role` = voorbereiding (default) of afwerking (toevoeging/topping)."""
    component = {
        "name": name,
        "total_pct": None,
        "confidence": confidence,
        "source_cells": None,
        "ingredients": ingredients,
        "components": [],
        "preparation_steps": [],
        "sanity": None,
        "role": role,
    }
    raw.setdefault("components", []).append(component)
    _register_child_index(raw, name, referencing=referencing)
    return component


def _register_child_index(raw: dict[str, Any], name: str, *, referencing: str | None) -> None:
    """Zet (of update) de boom-index-entry voor een gedefinieerd subrecept (de canonieke
    `DedupedChild`-vorm uit `match.py:_touch_child`). Idempotent op de genormaliseerde naam:
    bestaat de entry nog niet -> append met `defined: True`; bestaat 'm al -> markeer
    `defined` en vul `variants`/`referencing` aan zonder duplicaat. `link_count` blijft
    ongemoeid (de telling bij move_under is bestaand cosmetisch gedrag, buiten scope)."""
    norm = normalize_name(name)
    children = raw.setdefault("children", [])
    entry = next((c for c in children if c.get("normalized") == norm), None)
    if entry is None:
        children.append(
            {
                "canonical_name": name,
                "normalized": norm,
                "variants": [name],
                "link_count": 0,
                "referencing": [referencing] if referencing else [],
                "defined": True,
            }
        )
        return
    entry["defined"] = True
    if name not in entry.setdefault("variants", []):
        entry["variants"].append(name)
    if referencing and referencing not in entry.setdefault("referencing", []):
        entry["referencing"].append(referencing)


def _promote_ingredient(raw: dict[str, Any], child_norm: str) -> dict[str, Any] | None:
    """Promoveer een platte ingredient-regel (de bug-vorm) naar een eigen component.

    De regel wordt uit z'n recept gehaald en via `_register_component` als enige ingredient
    in een nieuwe component (rol voorbereiding) gezet - in zowel `components` als de
    boom-index, zodat 'm koppelbaar/nestbaar én zichtbaar wordt. None als geen regel matcht.
    """
    for recipe in raw.get("recipes", []):
        ingredients = recipe.get("ingredients", [])
        for idx, ingredient in enumerate(ingredients):
            if normalize_name(ingredient.get("ingredient_name", "")) == child_norm:
                row = ingredients.pop(idx)
                return _register_component(
                    raw,
                    row.get("ingredient_name", ""),
                    [row],
                    referencing=recipe.get("name"),
                    confidence=row.get("confidence", "hoog"),
                )
    return None


def _remove_ingredients_at(recipe: dict[str, Any], indices: list[int]) -> list[dict[str, Any]]:
    """Haal de gekozen ingredient-regels uit een recept en geef ze terug (oplopende volgorde).

    Fail-closed: valideer ELKE (gededupte) index binnen bereik vóór er ook maar één regel
    wordt gepopt, zodat een onbekende index `raw_parse` ongemoeid laat. Poppen gebeurt
    aflopend (van hoog naar laag) zodat eerdere indexen geldig blijven. Gedeeld met de
    delete-actie (COMMIT_3)."""
    ingredients = recipe.get("ingredients", [])
    unique = sorted(set(indices))
    for index in unique:
        if not 0 <= index < len(ingredients):
            raise ReviewEditError("Onbekende ingredient-index.")
    removed = {index: ingredients.pop(index) for index in reversed(unique)}
    return [removed[index] for index in unique]


def _group_to_component(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Voeg geselecteerde hoofdrecept-regels samen tot één nieuw subrecept (component).

    De regels worden uit het hoofdrecept gehaald en via `_register_component` als een nieuw
    subrecept (in BEIDE lijsten - inhoud + boom-index) geregistreerd; een link onder het
    hoofdrecept laat 'm in de OPBOUW-boom verschijnen. **Fail-closed**: onbekende recept-/
    ingredient-index of een naam die al als recept/component bestaat -> `ReviewEditError`
    zónder `raw_parse` te muteren (de botsing-check staat vóór het verwijderen)."""
    recipe = _recipe_at(raw, data["recipe_index"])
    name = data["component_name"]
    # Rol van het nieuwe subrecept: voorbereiding (voordeeg, default) of afwerking
    # (toevoeging/topping). De buitendeur beperkt de keuze al tot die twee.
    role = data.get("component_role", ComponentRole.VOORBEREIDING)
    if _find_node(raw, normalize_name(name)) is not None:
        raise ReviewEditError("Er bestaat al een recept of component met die naam.")
    rows = _remove_ingredients_at(recipe, data["ingredient_indices"])
    _register_component(raw, name, rows, referencing=recipe.get("name"), role=role)
    recipe.setdefault("components", []).append({"child_name": name, "role": role})
    _refresh_sanity_flags(raw, recipe)


def _delete_ingredients(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Verwijder geselecteerde regels uit een hoofdrecept en herbereken de sanity-vlaggen.

    **Fail-closed**: een onbekende recept-/ingredient-index -> `ReviewEditError` zónder
    `raw_parse` te muteren (`_remove_ingredients_at` valideert alle indexen vóór het poppen).
    De geen-bloem-vlag (advisory) wordt door `_refresh_sanity_flags` beheerd: verschijnt als
    de laatste bloem-regel weg is, verdwijnt weer zodra er bloem terugkomt."""
    recipe = _recipe_at(raw, data["recipe_index"])
    _remove_ingredients_at(recipe, data["ingredient_indices"])
    _refresh_sanity_flags(raw, recipe)


def _delete_child(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Verwijder een los sub-recept volledig uit de import: boom-index + component-definitie +
    reeds-gekozen koppeling + ouder-verwijzingen + de platte (starter-)regel die 'm voedt.

    Een los sub-recept (bv. een als starter herkende 'Rogge desem' die nergens in een
    opbouw-boom hangt) bood alleen koppelen-aan-bestaand; weghalen kon niet, het bleef als
    dood blok onderaan staan. Deze actie haalt 'm overal weg zodat hij niet bij de volgende
    `build_review` terugkomt. **Fail-closed**: een onbekende naam (geen enkele match) ->
    `ReviewEditError` zónder `raw_parse` te muteren."""
    child_norm = normalize_name(data["child_name"])
    touched = False

    children = raw.get("children", [])
    kept_children = [c for c in children if c.get("normalized") != child_norm]
    if len(kept_children) != len(children):
        raw["children"] = kept_children
        touched = True

    components = raw.get("components", [])
    kept_components = [c for c in components if normalize_name(c.get("name", "")) != child_norm]
    if len(kept_components) != len(components):
        raw["components"] = kept_components
        touched = True

    if child_norm in (raw.get("links") or {}):
        del raw["links"][child_norm]
        touched = True

    # Ouder-verwijzingen (component-links) in recepten + (resterende) componenten.
    for node in [*raw.get("recipes", []), *raw.get("components", [])]:
        before = node.get("components", [])
        after = [li for li in before if normalize_name(li.get("child_name", "")) != child_norm]
        if len(after) != len(before):
            node["components"] = after
            touched = True

    # De platte regel die 'm voedt (de starter-vorm): uit elk recept halen + sanity verversen.
    for recipe in raw.get("recipes", []):
        ingredients = recipe.get("ingredients", [])
        kept = [
            i for i in ingredients if normalize_name(i.get("ingredient_name", "")) != child_norm
        ]
        if len(kept) != len(ingredients):
            recipe["ingredients"] = kept
            _refresh_sanity_flags(raw, recipe)
            touched = True

    if not touched:
        raise ReviewEditError("Onbekend los sub-recept om te verwijderen.")


def _is_descendant(raw: dict[str, Any], ancestor_norm: str, candidate_norm: str) -> bool:
    """True als `candidate_norm` in de subboom onder `ancestor_norm` zit (naam-graaf).

    Volgt de component->component-links recursief met een `visited`-guard (cyclische data
    laat de check niet vastlopen)."""
    components_by_norm = {
        normalize_name(c["name"]): c for c in raw.get("components", []) if c.get("name")
    }
    visited: set[str] = set()

    def _walk(norm: str) -> bool:
        if norm in visited:
            return False
        visited.add(norm)
        component = components_by_norm.get(norm)
        if component is None:
            return False
        for link in component.get("components", []):
            sub = normalize_name(link.get("child_name", ""))
            if sub == candidate_norm or _walk(sub):
                return True
        return False

    return _walk(ancestor_norm)


def _recipe_at(raw: dict[str, Any], index: int) -> dict[str, Any]:
    recipes = raw.get("recipes", [])
    if not 0 <= index < len(recipes):
        raise ReviewEditError("Onbekende recept-index.")
    recipe: dict[str, Any] = recipes[index]
    return recipe


def _edit_ingredient(raw: dict[str, Any], data: dict[str, Any]) -> None:
    recipe = _recipe_at(raw, data["recipe_index"])
    ingredients = recipe["ingredients"]
    index = data["ingredient_index"]
    if not 0 <= index < len(ingredients):
        raise ReviewEditError("Onbekende ingredient-index.")
    ingredient = ingredients[index]
    # Een %- of gram-edit raakt de hoeveelheid; naam/is_flour staan los. De serializer
    # weert percentage + amount_grams samen, dus deze takken sluiten elkaar uit.
    if "amount_grams" in data:
        # Gram-edit: grammen zijn de waarheid. De getoonde % volgt uit de calc (afgeleid),
        # en confirm leidt bij bevestigen de verhouding uit de grammen af. percentage laten
        # we staan (de sanity-vlaggen rekenen daarop; ongemoeid = geen spook-vlag).
        ingredient["amount_grams"] = data["amount_grams"]
    elif "percentage" in data:
        _apply_percentage_edit(recipe, ingredient, float(data["percentage"]))
    for field in ("ingredient_name", "is_flour"):
        if field in data:
            ingredient[field] = data[field]
    _refresh_sanity_flags(raw, recipe)


def _find_component(raw: dict[str, Any], norm: str) -> dict[str, Any] | None:
    """Vind het subrecept-component met deze genormaliseerde naam in raw["components"]."""
    components: list[dict[str, Any]] = raw.get("components", [])
    for component in components:
        if normalize_name(component.get("name", "")) == norm:
            return component
    return None


def _edit_component_ingredient(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Bewerk één ingredient-regel van een SUBRECEPT (component), geadresseerd op naam.

    Spiegelt `_edit_ingredient` maar op een component i.p.v. een hoofdrecept: een gram-/%- of
    naam-/bloem-correctie op dezelfde manier. **Fail-closed**: onbekend component of een
    index buiten bereik -> `ReviewEditError` zónder `raw_parse` te muteren. Geen sanity-
    refresh: de recept-vlaggen (`run_sanity_checks`) lezen alleen de eigen ingredienten van
    een recept, niet de component-bloem; de getoonde %/gram/bloem-sommen herrekent
    `build_review` (via `review_calc.compute`) sowieso vers bij het herladen."""
    component = _find_component(raw, normalize_name(data["component_name"]))
    if component is None:
        raise ReviewEditError("Onbekend subrecept.")
    ingredients = component.get("ingredients", [])
    index = data["ingredient_index"]
    if not 0 <= index < len(ingredients):
        raise ReviewEditError("Onbekende ingredient-index.")
    ingredient = ingredients[index]
    if "amount_grams" in data:
        ingredient["amount_grams"] = data["amount_grams"]
    elif "percentage" in data:
        _apply_percentage_edit(component, ingredient, float(data["percentage"]))
    for field in ("ingredient_name", "is_flour"):
        if field in data:
            ingredient[field] = data[field]


def _component_at(raw: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Resolve het subrecept-component uit `component_name` (fail-closed bij onbekend)."""
    component = _find_component(raw, normalize_name(data["component_name"]))
    if component is None:
        raise ReviewEditError("Onbekend subrecept.")
    return component


def _mark_component_soak(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Markeer een waterregel van een SUBRECEPT als weekwater (spiegelt `_mark_soak`)."""
    component = _component_at(raw, data)
    ingredients = component.get("ingredients", [])
    index = data["ingredient_index"]
    if not 0 <= index < len(ingredients):
        raise ReviewEditError("Onbekende ingredient-index.")
    ingredients[index]["is_soak"] = bool(data["is_soak"])


def _delete_component_ingredients(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Verwijder geselecteerde regels uit een SUBRECEPT (spiegelt `_delete_ingredients`).

    **Fail-closed**: een onbekend subrecept of index buiten bereik -> `ReviewEditError` zónder
    `raw_parse` te muteren. Geen sanity-refresh: component-vlaggen worden niet als recept-vlag
    getoond en de getoonde sommen herrekent `build_review` sowieso vers."""
    component = _component_at(raw, data)
    _remove_ingredients_at(component, data["ingredient_indices"])


def _group_component_to_subrecipe(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Voeg geselecteerde regels van een SUBRECEPT samen tot een nieuw GENEST subrecept.

    Spiegelt `_group_to_component` maar de bron is een component i.p.v. een hoofdrecept: de
    regels verhuizen naar een nieuw component dat onder het bron-subrecept wordt gelinkt
    (grandchild-nesting). **Fail-closed**: onbekend bron-subrecept, index buiten bereik of een
    naam die al als recept/component bestaat -> `ReviewEditError` zónder `raw_parse` te muteren
    (de botsing-check staat vóór het verwijderen)."""
    component = _component_at(raw, data)
    name = data["new_component_name"]
    if _find_node(raw, normalize_name(name)) is not None:
        raise ReviewEditError("Er bestaat al een recept of component met die naam.")
    rows = _remove_ingredients_at(component, data["ingredient_indices"])
    _register_component(raw, name, rows, referencing=component.get("name"))
    component.setdefault("components", []).append({"child_name": name, "role": "voorbereiding"})


def _apply_percentage_edit(recipe: dict[str, Any], ingredient: dict[str, Any], pct: float) -> None:
    """Een %-correctie. In gram-modus (er is gram-bloem) wordt het % INTERN een gram-edit:
    de grammen worden uit het % t.o.v. de eigen bloem herrekend en OPGESLAGEN, zodat de
    correctie bij bevestigen telt (geen stille %-drop meer - zie Tripwire). Pct-only (geen
    gram-bloem): het % blijft de bron, zoals voorheen."""
    ingredient["percentage"] = pct
    flour = review_calc.own_flour_grams(recipe)
    if flour > 0:
        grams = (Decimal(str(pct)) / Decimal("100") * flour).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        ingredient["amount_grams"] = float(grams)


def _set_opbrengst(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Zet of wis de bevestigde batch-opbrengst op een hoofdrecept-node.

    Schrijft ``batch_yield_confirmed`` - het COMMIT_6-contract dat confirm leest
    om batch-modus aan te zetten. De geparste ``yield_count``/``yield_grams``
    blijven onaangeraakt (prefill-bron); alleen deze expliciete bevestiging telt,
    nooit stil aangezet. Leegmaken (batch_yield null) schrijft een EXPLICIETE
    ``None`` (sleutel blijft staan): de opt-out van de bakker, zodat de UI de
    prefill niet terugvult en "laat staan bij bevestigen" 'm niet alsnog doorzet
    (koude-blik-bevinding merge-gate). Confirm leest None als "geen batch".
    """
    recipe = _recipe_at(raw, data["recipe_index"])
    value = data.get("batch_yield")
    recipe["batch_yield_confirmed"] = int(value) if value is not None else None


def _resolve_flag(raw: dict[str, Any], data: dict[str, Any]) -> None:
    flags = raw.get("flags", [])
    index = data["flag_index"]
    if not 0 <= index < len(flags):
        raise ReviewEditError("Onbekende vlag-index.")
    flags[index]["resolution"] = data["resolution"]


def _mark_soak(raw: dict[str, Any], data: dict[str, Any]) -> None:
    """Markeer een waterregel als weekwater (telt niet mee voor de werkende hydratatie).

    De bakker beslist (niet de parse): welk water bij zaden/noten hoort staat nergens
    in de data, dus we gokken het niet - we laten het markeren (COMMIT_8c-tripwire).
    """
    recipe = _recipe_at(raw, data["recipe_index"])
    ingredients = recipe["ingredients"]
    index = data["ingredient_index"]
    if not 0 <= index < len(ingredients):
        raise ReviewEditError("Onbekende ingredient-index.")
    ingredients[index]["is_soak"] = bool(data["is_soak"])


def _amount(ingredient: dict[str, Any]) -> float:
    """De bruikbare hoeveelheid voor de display-rekensom: grammen indien aanwezig, anders %."""
    grams = ingredient.get("amount_grams")
    if grams is not None:
        return float(grams)
    pct = ingredient.get("percentage")
    return float(pct) if pct is not None else 0.0


def _hydration_view(recipe: dict[str, Any]) -> dict[str, Any] | None:
    """Display-rekensom (NIET de gedeelde calc): toegevoegd water / bloem.

    Werkende hydratatie = zonder het door de bakker als weekwater gemarkeerde water;
    totaal = al het toegevoegde water. Geen bloem of geen water -> None (niets tonen).
    """
    ingredients = recipe.get("ingredients", [])
    flour = sum(_amount(i) for i in ingredients if i.get("is_flour"))
    liquids = [i for i in ingredients if i.get("role") == "liquid"]
    total_water = sum(_amount(i) for i in liquids)
    if flour <= 0 or total_water <= 0:
        return None
    soak = sum(_amount(i) for i in liquids if i.get("is_soak"))
    total = round(total_water / flour * 100)
    working = round((total_water - soak) / flour * 100)
    return {"total": total, "working": working, "has_soak": soak > 0}


def _rename_node(
    recipe_import: RecipeImport, raw: dict[str, Any], node: dict[str, Any], new_name: str
) -> None:
    """Hernoem een recept/component DIRECT en in-place: de naam én elke verwijzing ernaar.

    In tegenstelling tot een uitgestelde `rename:`-markering (die de naam pas bij bevestigen
    omzette en de oude naam dus bezet liet) verandert dit de naam meteen, zodat de oude naam
    vrijkomt - nodig om b.v. een nieuw subrecept met die oude naam aan te maken. Omdat een naam
    een SLEUTEL is (ouders verwijzen via `child_name`, de boom-index/dedup en `links` zijn op de
    genormaliseerde naam gekeyd) verhuist élke verwijzing mee, anders breekt de opbouw-boom
    (ouder wijst naar een verdwenen kind).

    **Fail-closed** (ADR-0002, tweede laag): hernoemen naar een naam die al een ander recept/
    component in deze import is, of al een tenant-recept, weigert (`ReviewEditError`) zónder iets
    te muteren. Een pure hoofdletter-/spatie-variant van de eigen naam (zelfde genormaliseerd)
    mag wél - dat is geen botsing maar een correctie."""
    old_norm = normalize_name(node.get("name", ""))
    new_norm = normalize_name(new_name)
    if new_norm != old_norm:
        # Incl. gearchiveerde recepten (unique_together telt die mee): hernoemen NAAR een bezette
        # naam - ook een gearchiveerde - moet weigeren, anders blokkeert confirm 'm alsnog stil.
        existing_norms = _existing_recipe_norms_all(recipe_import)
        if new_norm in existing_norms or _find_node(raw, new_norm) is not None:
            raise ReviewEditError(
                "Die naam bestaat al; kies een andere of koppel aan het bestaande recept."
            )
    node["name"] = new_name
    # Ouder-verwijzingen (child_name) in elk recept én component die naar de oude naam wezen.
    for holder in (*raw.get("recipes", []), *raw.get("components", [])):
        for link in holder.get("components", []):
            if normalize_name(link.get("child_name", "")) == old_norm:
                link["child_name"] = new_name
    # Boom-index (gededupte children) op de genormaliseerde naam.
    for child in raw.get("children", []):
        if child.get("normalized") == old_norm:
            child["canonical_name"] = new_name
            child["normalized"] = new_norm
            variants = child.setdefault("variants", [])
            if new_name not in variants:
                variants.append(new_name)
    # Gekozen koppeling (genormaliseerde sleutel) verhuist mee.
    links = raw.get("links")
    if isinstance(links, dict) and old_norm in links:
        links[new_norm] = links.pop(old_norm)
    # Een eventuele oude (uitgestelde) rename-/resolutie-markering is na een directe hernoem
    # betekenisloos - de naam staat nu goed.
    node.pop("conflict_resolution", None)


def _resolve_conflict(
    recipe_import: RecipeImport, raw: dict[str, Any], data: dict[str, Any]
) -> None:
    """Los het naam-conflict van een HOOFDrecept op (koppelen/overslaan of direct hernoemen).

    Hernoemen is een **directe** in-place hernoem (`_rename_node`): de naam verandert meteen en
    de oude naam komt vrij. Koppelen/overslaan blijven een resolutie-markering die confirm leest.
    """
    recipe = _recipe_at(raw, data["recipe_index"])
    resolution = data["conflict_resolution"]
    if resolution == "rename":
        _rename_node(recipe_import, raw, recipe, data["new_name"])
    else:
        recipe["conflict_resolution"] = resolution


def _resolve_component_conflict(
    recipe_import: RecipeImport, raw: dict[str, Any], data: dict[str, Any]
) -> None:
    """Adresseer een naam-conflict op een COMPONENT (voordeeg/soaker), niet een hoofdrecept.

    Spiegelt `_resolve_conflict`, maar lokaliseert het doel in `raw["components"]` via
    `component_name` (`_recipe_at` bereikt alleen `raw["recipes"]`, dus een component was
    onbereikbaar voor hernoemen). Hernoemen is **direct** (`_rename_node`, incl. de fail-closed
    collision-check en het meeverhuizen van alle verwijzingen); koppelen/overslaan blijven een
    resolutie-markering. Fail-closed: een onbekende component-naam weigert zónder mutatie."""
    target_norm = normalize_name(data["component_name"])
    component = next(
        (c for c in raw.get("components", []) if normalize_name(c.get("name", "")) == target_norm),
        None,
    )
    if component is None:
        raise ReviewEditError("Onbekende component om het naam-conflict op te lossen.")
    resolution = data["conflict_resolution"]
    if resolution == "rename":
        _rename_node(recipe_import, raw, component, data["new_name"])
    else:
        component["conflict_resolution"] = resolution


def _refresh_sanity_flags(raw: dict[str, Any], recipe_dict: dict[str, Any]) -> None:
    """Herbereken de sanity-vlaggen van één recept na een edit (vlag opgelost/bijgewerkt)."""
    fresh = [asdict(flag) for flag in run_sanity_checks(_recipe_from_dict(recipe_dict))]
    name = recipe_dict["name"]
    kept = [
        flag
        for flag in raw.get("flags", [])
        if not (flag.get("subject") == name and flag.get("kind") in _SANITY_KINDS)
    ]
    raw["flags"] = kept + fresh


def _recipe_from_dict(recipe_dict: dict[str, Any]) -> ParsedRecipe:
    return ParsedRecipe(
        name=recipe_dict["name"],
        total_pct=recipe_dict.get("total_pct"),
        confidence=recipe_dict.get("confidence", "hoog"),
        source_cells=recipe_dict.get("source_cells"),
        # role-default voor oudere raw_parse zonder de COMMIT_3-rol; review-eigen extra's
        # (bv. is_soak) strippen zodat ParsedIngredient niet op een onbekend veld klapt.
        ingredients=[
            ParsedIngredient(
                **{
                    "role": "other",
                    **{k: v for k, v in ing.items() if k in _PARSED_INGREDIENT_FIELDS},
                }
            )
            for ing in recipe_dict["ingredients"]
        ],
        components=[ComponentLink(**link) for link in recipe_dict.get("components", [])],
        preparation_steps=list(recipe_dict.get("preparation_steps", [])),
        sanity=None,
        role=recipe_dict.get("role"),
    )
