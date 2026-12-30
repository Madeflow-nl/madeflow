"""Conventie-voorstel bij her-import (kennisbank).

Stelt bij een nieuwe import een conventie VOOR aan de mens; nooit auto-toegepast en
nooit via de parse-prompt (die blijft bevroren/deterministisch). Drie bronnen met
een harde muur ertussen:

- ``eigen_profiel`` (COMMIT_7a): het bevestigde profiel van DEZE bakker zelf
  (tenant-privé, via ``convention_profile.get_convention``). Specifieke details
  blijven binnen de tenant.
- ``bibliotheek`` (COMMIT_7b): een platform-brede, GEANONIMISEERDE golden-case die
  het conventie-TYPE herkent over bakkers heen, zonder ooit recept-inhoud van een
  andere bakker te tonen.
- ``gedetecteerd`` (COMMIT_8b): de conventie die in DIT bestand zelf gedetecteerd is
  (de COMMIT_4-detectie), als vangnet zodat een eerste bevestiging mogelijk is en de
  kennisbank gevoed wordt. Bevestigen (``confirm_convention``) sluit de lus:
  tenant-profiel opslaan + de geanonimiseerde bibliotheek voeden.

Fail-closed: geen profiel/match/detectie -> geen voorstel, gewone review.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.db.models import F

from recipes.models_convention import BakerRecipeConvention, GoldenConventionCase
from recipes.models_import import RecipeImport
from recipes.services.recipe_import.convention_profile import get_convention, save_convention
from recipes.services.recipe_import.schema import FLOUR_BASIS, RECIPE_TYPES

# Generieke, tenant-loze zinnetjes bij een bibliotheek-voorstel: nooit de woorden van
# een andere bakker, alleen het herkende type in mensentaal.
_LIBRARY_SUMMARIES = {
    "main_flour": (
        "Vergelijkbare recepten rekenen de eigen bloem als 100% (het voordeeg staat er "
        "los bovenop). Klopt dat hier ook?"
    ),
    "total_flour": (
        "Vergelijkbare recepten rekenen alle bloem als 100%, het voordeeg meegerekend. "
        "Klopt dat hier ook?"
    ),
    "unknown": "Bij vergelijkbare recepten was de bloem-basis niet eenduidig; controleer dit zelf.",
}

# Zinnetjes bij een GEDETECTEERDE conventie (uit dit bestand zelf): de derde bron, voor
# de eerste keer dat een bakker er nog geen profiel/bibliotheek-match voor heeft. Zo komt
# er een eerste bevestiging die de kennisbank voedt (anders blijft die leeg).
_DETECTED_SUMMARIES = {
    "main_flour": (
        "Ik zie dat je de eigen bloem als 100% rekent - het voordeeg staat er los "
        "bovenop. Zal ik dat onthouden als jouw manier van noteren?"
    ),
    "total_flour": (
        "Ik zie dat je alle bloem als 100% rekent - het voordeeg telt mee. Zal ik dat "
        "onthouden als jouw manier van noteren?"
    ),
}


@dataclass
class ConventionProposal:
    """Een voorgestelde conventie voor de review; de mens beslist of die geldt."""

    summary: str
    data: dict[str, Any]
    # eigen_profiel (tenant-prive) | bibliotheek (geanonimiseerd) | gedetecteerd (dit bestand)
    source: str


def propose_convention(recipe_import: RecipeImport) -> ConventionProposal | None:
    """Stel een conventie voor deze import voor, of None als er niets te voorstellen is.

    Drie bronnen op volgorde: het EIGEN bevestigde profiel (tenant-prive, COMMIT_7a) wint
    altijd; daarna de platform-brede geanonimiseerde bibliotheek (COMMIT_7b); en als geen
    van beide iets oplevert, de conventie die in DIT bestand gedetecteerd is (COMMIT_8b) -
    zodat een eerste bevestiging mogelijk is en de kennisbank gevoed wordt. None = niets
    voor te stellen.
    """
    profile = get_convention(recipe_import.tenant)
    if profile is not None:
        return ConventionProposal(
            summary=profile.summary,
            data=dict(profile.data or {}),
            source="eigen_profiel",
        )
    return propose_from_library(recipe_import) or _detected_proposal(recipe_import)


def _detected_proposal(recipe_import: RecipeImport) -> ConventionProposal | None:
    """Leid uit de recepten van DIT bestand de meest voorkomende bloem-basis af (de
    COMMIT_4-detectie) en bied die aan ter bevestiging. Alleen main_flour/total_flour
    zijn zinvol om te onthouden; geen eenduidige basis -> None (niet raden)."""
    recipes = (recipe_import.raw_parse or {}).get("recipes", [])
    bases = [
        r.get("flour_basis")
        for r in recipes
        if r.get("flour_basis") in ("main_flour", "total_flour")
    ]
    if not bases:
        return None
    basis = max(set(bases), key=bases.count)
    types = [r.get("recipe_type") for r in recipes if r.get("recipe_type") in RECIPE_TYPES]
    recipe_type = max(set(types), key=types.count) if types else ""
    return ConventionProposal(
        summary=_DETECTED_SUMMARIES[basis],
        data={"flour_basis": basis, "recipe_type": recipe_type},
        source="gedetecteerd",
    )


def confirm_convention(
    recipe_import: RecipeImport,
    *,
    summary: str,
    data: dict[str, Any] | None = None,
    actor: Any = None,
) -> BakerRecipeConvention:
    """Bevestig de conventie van deze bakker: sla het tenant-profiel op EN voed de
    geanonimiseerde bibliotheek. Sluit de kennisbank-lus (8b). Fail-closed via
    `save_convention` (lege zin -> ConventionError, dan geen golden-case)."""
    data = data or {}
    convention = save_convention(recipe_import.tenant, summary=summary, data=data, actor=actor)
    record_golden_case(
        recipe_import,
        flour_basis=str(data.get("flour_basis") or ""),
        recipe_type=str(data.get("recipe_type") or ""),
    )
    return convention


def _signature(recipe: dict[str, Any]) -> str:
    """Geanonimiseerde structuur-vingerafdruk: alleen tellingen, geen namen/bedragen/bakker.

    flour = aantal bloemstromen (is_flour), other = de rest, voordeeg = heeft het recept
    een component-koppeling. Onmogelijk om er een recept uit te reconstrueren.
    """
    ingredients = recipe.get("ingredients", [])
    flour = sum(1 for i in ingredients if i.get("is_flour"))
    other = len(ingredients) - flour
    voordeeg = 1 if recipe.get("components") else 0
    return f"flour={flour};other={other};voordeeg={voordeeg}"


def record_golden_case(
    recipe_import: RecipeImport, *, flour_basis: str, recipe_type: str = ""
) -> int:
    """Leg de GEANONIMISEERDE structuur-signaturen van een bevestigde import vast.

    Per uniek structuur-patroon een upsert in de platform-brede bibliotheek
    (confirm_count++ bij herhaling). Bewaart ALLEEN de signatuur + het conventie-type,
    nooit recept-inhoud of tenant-identiteit. Fail-closed: een onbekende `flour_basis`
    legt niets vast. Geeft het aantal vastgelegde signaturen terug.
    """
    if flour_basis not in FLOUR_BASIS:
        return 0
    rt = recipe_type if recipe_type in RECIPE_TYPES else ""
    raw = recipe_import.raw_parse or {}
    signatures = {_signature(r) for r in raw.get("recipes", [])}
    for sig in signatures:
        case, created = GoldenConventionCase.objects.get_or_create(
            signature=sig,
            flour_basis=flour_basis,
            recipe_type=rt,
            defaults={"confirm_count": 1},
        )
        if not created:
            GoldenConventionCase.objects.filter(pk=case.pk).update(
                confirm_count=F("confirm_count") + 1
            )
    return len(signatures)


def propose_from_library(recipe_import: RecipeImport) -> ConventionProposal | None:
    """Stel op basis van de geanonimiseerde bibliotheek een conventie-TYPE voor.

    Exacte signatuur-match, hoogste `confirm_count` wint. Levert een GENERIEK zinnetje +
    het type (`source=bibliotheek`); nooit de woorden of getallen van een andere bakker.
    Fail-closed: geen signatuur of geen match -> None.
    """
    raw = recipe_import.raw_parse or {}
    signatures = {_signature(r) for r in raw.get("recipes", [])}
    if not signatures:
        return None
    case: GoldenConventionCase | None = (
        GoldenConventionCase.objects.filter(signature__in=signatures)
        .order_by("-confirm_count", "signature")
        .first()
    )
    if case is None:
        return None
    summary = _LIBRARY_SUMMARIES.get(case.flour_basis, _LIBRARY_SUMMARIES["unknown"])
    return ConventionProposal(
        summary=summary,
        data={"flour_basis": case.flour_basis, "recipe_type": case.recipe_type},
        source="bibliotheek",
    )
