"""Read-side helpers voor de review-weergave: structuur-suggestie, child-
verrijking en de opbouw-boom. Puur (geen queries, geen mutaties); afgesplitst van
``review.py`` om onder de file-size-backstop te blijven (ADR-0007). ``build_review``
in ``review.py`` roept deze aan."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from recipes.services.recipe_import import review_calc, review_match, structure_match
from recipes.services.recipe_import.match import normalize_name


def _structure_suggestion(
    recipe: dict[str, Any],
    children_by_name: dict[str, dict[str, Any]],
    structure_trees: list[Any],
    self_norm: str,
) -> dict[str, Any] | None:
    """De sterkste structuur-match voor dit recept als serialiseerbaar dict (score + diff).
    Sluit een exacte-naam-treffer uit: dat is het `match_suggestion`-pad, geen "lijkt op
    zichzelf". None als er geen kandidaat boven de drempel is."""
    matches = structure_match.match_against(recipe, children_by_name, structure_trees)
    top = next((m for m in matches if normalize_name(m.recipe_name) != self_norm), None)
    return asdict(top) if top is not None else None


def _enrich_children(
    raw: dict[str, Any],
    components_by_norm: dict[str, dict[str, Any]],
    children_by_name: dict[str, dict[str, Any]],
    existing_by_norm: dict[str, dict[str, Any]],
    existing_ings_by_id: dict[int, list[str]],
    existing_norms_all: set[str],
) -> dict[str, dict[str, Any]]:
    """Verrijk elke gededupte child (raw["children"]) één keer; terug als map per
    genormaliseerde naam. Een GEDEFINIEERDE child krijgt zijn component-ingredienten + de
    consistente calc-waarden; een ONGEDEFINIEERDE child blijft kaal (geen opbouw - T6, niets
    te verzinnen). Puur: `compute` doet geen queries. COMMIT_5: een child die exact-
    genormaliseerd matcht met een bestaand tenant-recept krijgt een `match_suggestion` + de
    reeds-gekozen `linked_recipe_id` uit raw["links"]. De match gaat door de fail-closed
    inhoud-toets (`review_match.match_suggestion_for`): naam alleen is niet genoeg. Botst de naam
    alleen met een GEARCHIVEERD recept (geen active match om aan te koppelen), dan krijgt de node
    `archived_name_conflict` zodat de UI hernoemen aanbiedt i.p.v. een lege koppel-picker."""
    links = raw.get("links", {})
    enriched: dict[str, dict[str, Any]] = {}
    for child in raw.get("children", []):
        norm = child.get("normalized")
        if norm is None:
            continue
        item = {**child}
        component = components_by_norm.get(norm) if child.get("defined") else None
        if component is not None:
            item["ingredients"] = component.get("ingredients", [])
            item["calc"] = review_calc.compute(component, children_by_name)
        match = existing_by_norm.get(norm)
        if match is not None:
            suggestion = review_match.match_suggestion_for(match, component, existing_ings_by_id)
            if suggestion is not None:
                item["match_suggestion"] = suggestion
        elif norm not in links and norm in existing_norms_all:
            # Naam alleen bezet door een gearchiveerd recept: koppelen kan niet (dood recept),
            # dus de UI biedt hernoemen aan. Zonder dit signaal zou confirm 'm stil blokkeren.
            item["archived_name_conflict"] = True
        if norm in links:
            item["linked_recipe_id"] = links[norm]
        # De gekozen conflict-resolutie van het bijbehorende component (COMMIT_3): de boom-node
        # draagt 'm zodat de UI de done-staat ("wordt geïmporteerd als ...") server-led toont,
        # net als match_suggestion/linked_recipe_id. Geen JS-kopie van de raw_parse-staat.
        resolved = component.get("conflict_resolution") if component is not None else None
        if resolved:
            item["conflict_resolution"] = resolved
        enriched[norm] = item
    return enriched


def _build_tree(
    recipe: dict[str, Any],
    enriched: dict[str, dict[str, Any]],
    components_by_norm: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """De opbouw-boom van één recept als platte, tree-geordende lijst (nesting-COMMIT_3).

    Elke knoop draagt guide-info voor de weergave (een file-tree-lijn │ ├ └): `guides` (per
    voorouder-niveau: loopt het kanaal door ONDER deze knoop?), `connector` ('tee' = nog
    siblings eronder, 'elbow' = laatste kind) en `depth`. De boom wortelt bij het recept:
    z'n directe `components` zijn depth 0, daaronder recursief de componenten die elk
    component zelf aanroept. `visited`-guard: elke (klein)kind verschijnt één keer (gedeelde
    child + cyclische data fail-soft). Puur: geen queries."""
    nodes: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _walk(norm: str, guides: list[bool], is_last: bool, depth: int) -> None:
        item = enriched.get(norm)
        if item is None or norm in visited:
            return
        visited.add(norm)
        nodes.append(
            {
                **item,
                "guides": guides,
                "connector": "elbow" if is_last else "tee",
                "depth": depth,
                "tree_key": norm,
            }
        )
        component = components_by_norm.get(norm)
        sublinks = component.get("components", []) if component is not None else []
        for i, sublink in enumerate(sublinks):
            _walk(
                normalize_name(sublink.get("child_name", "")),
                [*guides, not is_last],
                i == len(sublinks) - 1,
                depth + 1,
            )

    links = recipe.get("components", [])
    for i, link in enumerate(links):
        _walk(normalize_name(link.get("child_name", "")), [], i == len(links) - 1, 0)
    return nodes
