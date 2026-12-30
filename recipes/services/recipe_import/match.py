"""Match/classificeer-service: het geparste resultaat verrijken met vlaggen.

Dedupt child-recepten (desems/voordegen) over spelvarianten, markeert near-matches
en ongedefinieerde childs, scheidt recept van experiment/ruis, en draait de
sanity-checks. **Conservatief**: liever flaggen dan fout samenvoegen, en nooit
ingredienten verzinnen voor een child zonder opbouw. Tenant-agnostisch, puur op de
datastructuur uit COMMIT_5; geen DB-writes, geen recept-aanmaak.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from recipes.services.recipe_import.schema import (
    ComponentLink,
    ParsedIngredient,
    ParsedRecipe,
    ParseResult,
)

# Naam-signalen voor een desem/voordeeg dat als ingredient-regel voorkomt (gedaante C).
STARTER_KEYWORDS = frozenset({"levain", "desem", "zuurdesem", "poolish", "biga"})
# Een expliciet "(soaker)"-label bij een ingredient-regel: het signaal dat de bakker (of
# het model) die rij bij de weekmix/soaker rekende. De vangnet (`group_soakers`) groepeert
# ALLEEN zo gelabelde rijen - ongelabelde rijen blijven staan (geen gok).
SOAKER_LABEL_RE = re.compile(r"\s*\(\s*soakers?\s*\)\s*", re.IGNORECASE)
SOAKER_NAME = "Soaker"
RUIS_KEYWORDS = frozenset(
    {"bestelling", "kosten", "omzet", "voorraad", "klant", "planning", "trace", "particulier"}
)
EXPERIMENT_KEYWORDS = frozenset({"test", "experiment", "proef"})

RECIPE = "recept"
EXPERIMENT = "experiment"
RUIS = "ruis"


@dataclass
class DedupedChild:
    """Een uniek child-recept na samenvoegen van spelvarianten."""

    canonical_name: str
    normalized: str
    variants: list[str]
    link_count: int
    referencing: list[str]
    defined: bool  # is er een opbouw-blok (voordeeg-definitie) voor deze child?


@dataclass
class Flag:
    """Een twijfel die in de review een beslispunt wordt (kind + waarom + onderwerp)."""

    kind: str  # near_match | undefined_child | flour_sum | total_mismatch | geen_bloem | experiment | ruis | conventie_onbekend | recept_type
    message: str
    subject: str


@dataclass
class EnrichedResult:
    """Het verrijkte resultaat: recepten + gededupte childs + labels + vlaggen."""

    recipes: list[ParsedRecipe]
    children: list[DedupedChild]
    classifications: dict[str, str]
    flags: list[Flag] = field(default_factory=list)


def normalize_name(name: str) -> str:
    """Conservatieve normalisatie: lowercase + alle whitespace weg."""
    return re.sub(r"\s+", "", name.strip().lower())


def is_starter_name(name: str) -> bool:
    """Een ingredient-naam die op een desem/voordeeg duidt (gedaante C)."""
    norm = normalize_name(name)
    return any(keyword in norm for keyword in STARTER_KEYWORDS)


def _is_soaker_row(ingredient: ParsedIngredient) -> bool:
    """Draagt deze rij een expliciet '(soaker)'-label (in de naam of de brontekst)?"""
    return bool(
        SOAKER_LABEL_RE.search(ingredient.ingredient_name)
        or SOAKER_LABEL_RE.search(ingredient.source_text)
    )


def _strip_soaker_label(name: str) -> str:
    """Haal de '(soaker)'-suffix uit een naam ('Lijnzaad (soaker)' -> 'Lijnzaad')."""
    return SOAKER_LABEL_RE.sub(" ", name).strip()


def group_soakers(parse_result: ParseResult) -> ParseResult:
    """Vangnet onder de prompt: groepeer expliciet '(soaker)'-gelabelde rijen tot één Soaker.

    Tweede laag (net als buitendeur + service): de prompt (sectie 3) levert de soaker
    idealiter al als component; deze deterministische vangnet vangt soaker-rijen die plat
    in het hoofddeeg bleven staan en die expliciet '(soaker)' dragen. Zaden + het
    bijbehorende weekvocht verhuizen samen naar één 'Soaker' (rol voorbereiding), de
    '(soaker)'-suffix wordt uit de namen gestript. Ongelabelde rijen blijven staan: de
    bloem-basis en het hoofddeeg-vocht van het hoofddeeg blijven dus intact (fail-soft).

    Per recept met soaker-rijen ontstaat één Soaker-component; cross-recept-dedup is de
    taak van de review (`dedup_children`), niet van deze vangnet.
    """
    new_recipes: list[ParsedRecipe] = []
    new_soakers: list[ParsedRecipe] = []
    soaker_norm = normalize_name(SOAKER_NAME)
    for recipe in parse_result.recipes:
        soaker_rows = [i for i in recipe.ingredients if _is_soaker_row(i)]
        if not soaker_rows:
            new_recipes.append(recipe)
            continue
        kept = [i for i in recipe.ingredients if not _is_soaker_row(i)]
        stripped = [
            replace(row, ingredient_name=_strip_soaker_label(row.ingredient_name))
            for row in soaker_rows
        ]
        new_soakers.append(
            ParsedRecipe(
                name=SOAKER_NAME,
                total_pct=None,
                confidence="hoog",
                source_cells=None,
                ingredients=stripped,
                role="voorbereiding",
            )
        )
        already_linked = any(
            normalize_name(link.child_name) == soaker_norm for link in recipe.components
        )
        link = ComponentLink(child_name=SOAKER_NAME, role="voorbereiding")
        new_links = recipe.components if already_linked else [*recipe.components, link]
        new_recipes.append(replace(recipe, ingredients=kept, components=new_links))
    return ParseResult(recipes=new_recipes, components=[*parse_result.components, *new_soakers])


def dedup_children(parse_result: ParseResult) -> tuple[list[DedupedChild], list[Flag]]:
    """Voeg child-referenties samen per genormaliseerde naam; markeer near-matches + ongedefinieerd."""
    defined = {normalize_name(c.name) for c in parse_result.components}
    children: dict[str, DedupedChild] = {}
    # Seed de gedefinieerde voordegen (bestaan ook met 0 koppelingen).
    for component in parse_result.components:
        _touch_child(children, component.name, subject=None, defined=defined)
    # Koppelingen: expliciete component-links + starter-ingredienten (gedaante C).
    for recipe in [*parse_result.recipes, *parse_result.components]:
        for link in recipe.components:
            _touch_child(children, link.child_name, subject=recipe.name, defined=defined)
        for ingredient in recipe.ingredients:
            if is_starter_name(ingredient.ingredient_name):
                _touch_child(
                    children, ingredient.ingredient_name, subject=recipe.name, defined=defined
                )
    result = list(children.values())
    return result, _child_flags(result)


def _touch_child(
    children: dict[str, DedupedChild], raw_name: str, *, subject: str | None, defined: set[str]
) -> None:
    norm = normalize_name(raw_name)
    child = children.get(norm)
    if child is None:
        child = DedupedChild(
            canonical_name=raw_name,
            normalized=norm,
            variants=[],
            link_count=0,
            referencing=[],
            defined=norm in defined,
        )
        children[norm] = child
    if raw_name not in child.variants:
        child.variants.append(raw_name)
    if subject is not None:  # alleen echte koppelingen tellen, niet de loutere definitie
        child.link_count += 1
        child.referencing.append(subject)


def _child_flags(children: list[DedupedChild]) -> list[Flag]:
    flags: list[Flag] = []
    for child in children:
        if not child.defined and child.link_count:
            flags.append(
                Flag(
                    "undefined_child",
                    f"'{child.canonical_name}' wordt {child.link_count}x gebruikt maar nergens "
                    "uitgewerkt; beslis: ingredient / later invullen / koppelen aan bestaand.",
                    child.canonical_name,
                )
            )
    for outer in children:
        for inner in children:
            if outer.normalized != inner.normalized and outer.normalized in inner.normalized:
                flags.append(
                    Flag(
                        "near_match",
                        f"'{outer.canonical_name}' lijkt op '{inner.canonical_name}'; niet "
                        "automatisch samengevoegd, controleer.",
                        inner.canonical_name,
                    )
                )
    return flags


def classify(parse_result: ParseResult) -> dict[str, str]:
    """Label elk recept recept/experiment/ruis op basis van naam-signalen + structuur."""
    labels: dict[str, str] = {}
    for recipe in parse_result.recipes:
        norm = normalize_name(recipe.name)
        if not recipe.ingredients or any(k in norm for k in RUIS_KEYWORDS):
            labels[recipe.name] = RUIS
        elif any(k in norm for k in EXPERIMENT_KEYWORDS):
            labels[recipe.name] = EXPERIMENT
        else:
            labels[recipe.name] = RECIPE
    return labels


def run_sanity_checks(recipe: ParsedRecipe) -> list[Flag]:
    """Vlaggen: bloem-procenten != 100, en bron-totaal vs som-ingredienten mismatch."""
    flags: list[Flag] = []
    flour_sum = sum(i.percentage or 0 for i in recipe.ingredients if i.is_flour and i.percentage)
    has_flour = any(i.is_flour and i.percentage for i in recipe.ingredients)
    if has_flour and abs(flour_sum - 100) > 0.5:
        flags.append(
            Flag(
                "flour_sum", f"bloem-procenten tellen op tot {flour_sum}%, niet 100%.", recipe.name
            )
        )
    # Geen-bloem-waarschuwing (advisory): een recept met ingredienten maar zonder enkele
    # bloem-regel kan geen hydratatie berekenen. Bewust op is_flour-aanwezigheid (niet de
    # percentage-eis van has_flour): ook een gram-recept zonder %'s moet dit vangen.
    if recipe.ingredients and not any(i.is_flour for i in recipe.ingredients):
        flags.append(
            Flag(
                "geen_bloem",
                "Dit recept heeft geen bloem; de hydratatie kan niet berekend worden.",
                recipe.name,
            )
        )
    if recipe.total_pct is not None:
        all_sum = sum(i.percentage or 0 for i in recipe.ingredients if i.percentage)
        if abs(all_sum - recipe.total_pct) > 0.5:
            flags.append(
                Flag(
                    "total_mismatch",
                    f"som ingredienten {all_sum} wijkt af van bron-totaal {recipe.total_pct}.",
                    recipe.name,
                )
            )
    return flags


def convention_flags(recipe: ParsedRecipe) -> list[Flag]:
    """Vlag de ONZEKERE conventie-gevallen (detectie uit COMMIT_4; toepassen pas in COMMIT_6).

    Een helder-gedetecteerde conventie (main_flour/total_flour) is data voor de review,
    geen vlag - alleen het onbepaalbare en het niet-deeg-type vragen om een mens.
    """
    flags: list[Flag] = []
    if recipe.flour_basis == "unknown":
        flags.append(
            Flag(
                "conventie_onbekend",
                "kon de bloem-basis niet bepalen (telt de 100% de eigen of de totale bloem?); "
                "controleer.",
                recipe.name,
            )
        )
    if recipe.recipe_type == "cake":
        flags.append(
            Flag(
                "recept_type",
                f"'{recipe.name}' lijkt een cake/consumentrecept, geen ambachtelijk deeg; "
                "bakkers-% mogelijk niet zinvol.",
                recipe.name,
            )
        )
    return flags


def enrich(parse_result: ParseResult) -> EnrichedResult:
    """Orkestreer dedup + classificatie + sanity; voeg vlaggen toe, voeg niets onzekers stil samen."""
    classifications = classify(parse_result)
    children, flags = dedup_children(parse_result)
    for recipe in parse_result.recipes:
        flags.extend(run_sanity_checks(recipe))
        flags.extend(convention_flags(recipe))
    for name, label in classifications.items():
        if label != RECIPE:
            flags.append(Flag(label, f"'{name}' gelabeld als {label}; meenemen?", name))
    return EnrichedResult(
        recipes=parse_result.recipes,
        children=children,
        classifications=classifications,
        flags=flags,
    )
