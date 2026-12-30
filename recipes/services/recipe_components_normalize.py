"""Gedeelde normalisatie over de top-level component-lijst van een recept.

Eén bron van waarheid die create EN beide update-paden delen, zodat geen enkel
JS-pad een dubbele subrecept-koppeling kan laten ontstaan (ADR-0002 regel 2:
service als fail-closed vangnet voor callers die de buitendeur overslaan).

Waarheids-contract `normalize_components`:
- Retourneert een NIEUWE lijst top-level component_inputs (muteert de input niet),
  in dezelfde volgorde, waarin:
  (a) letterlijke duplicaten (zelfde `child_recipe_id` twee keer top-level) zijn
      gededupliceerd (eerste voorkomen wint), en
  (b) een top-level kind dat al afstammeling is van een ANDER top-level kind stil
      is weggelaten (de overbodige root-koppeling).
- Voegt NOOIT iets toe en koppelt nooit een vreemd recept: een `child_recipe_id`
  dat niet tenant-eigen is, blijft ongemoeid in de lijst staan, zodat de bestaande
  tenant-check verderop (Recipe.objects.get(..., tenant=tenant)) hem alsnog met een
  nette 400 afwijst (fail-closed).

de eigenaar koos voor stil rechtzetten: dit is normalisatie (weglaten/dedup), geen
400-afwijzing. De IntegrityError->400 in de view is de harde rand eronder.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Protocol

from core.logging import get_logger

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.services.recipe_create import ComponentInput

logger = get_logger(__name__)


class _HasGramsAndPercentage(Protocol):
    """Wat de derive-helper nodig heeft: zowel IngredientInput als ComponentInput
    dragen deze twee velden, dus één helper dekt beide save-paden (single source)."""

    percentage: Decimal | None
    amount_grams: Decimal | None


def apply_derived_percentages(
    items: Sequence[_HasGramsAndPercentage],
    flour_grams: Decimal | None,
    *,
    context: str = "",
) -> None:
    """Vul ontbrekende percentages aan uit grammen voor een pct/gram-mix-recept.

    Voor elk item met `amount_grams` maar zonder `percentage` wordt het percentage
    afgeleid als `amount_grams / flour_grams * 100` (zelfde quantize als
    `recipe_create._create_composition`). De items worden in-place gemuteerd, zodat
    het recreate-pad daarna het ingevulde percentage opslaat en de engine het
    onderdeel/ingredient in pct-modus meeschaalt i.p.v. een rauwe gram-waarde te
    gebruiken (component) of de regel stil over te slaan (ingredient).

    Fail-closed: zonder bloem-basis (`flour_grams` None of <= 0) wordt NIETS geraden.
    De gram-only-staat blijft staan, zodat de engine hem zichtbaar signaleert (C3)
    i.p.v. een verzonnen percentage. Er volgt dan één waarschuwing, maar alleen als
    er daadwerkelijk een afleidbaar item was (anders is er niets aan de hand).
    """
    needs_derive = [it for it in items if it.percentage is None and it.amount_grams is not None]
    if not needs_derive:
        return

    if not flour_grams or flour_grams <= 0:
        # fail-closed: geen bloem-basis -> niet raden, zichtbaar laten voor de engine (C3)
        logger.warning(
            "recipe_derive_pct_geen_bloembasis",
            context=context,
            gram_only_items=len(needs_derive),
        )
        return

    for it in needs_derive:
        assert it.amount_grams is not None  # door needs_derive-filter; voor mypy
        it.percentage = (it.amount_grams / flour_grams * Decimal("100")).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )


def normalize_components(
    component_inputs: list[ComponentInput],
    tenant: Tenant,
) -> list[ComponentInput]:
    """Laat overbodige/dubbele top-level subrecept-koppelingen stil vallen.

    Zie het module-docstring voor het volledige waarheids-contract.
    """
    from recipes.models import Recipe
    from recipes.services.recipe_allergens import get_all_nested_compositions

    # 1. Dedup letterlijke top-level dubbels op child_recipe_id (eerste wint,
    #    volgorde behouden). Inline new_recipe_data heeft geen id en blijft staan.
    seen_child_ids: set[int] = set()
    deduped: list[ComponentInput] = []
    for ci in component_inputs:
        cid = ci.child_recipe_id
        if cid is not None and cid in seen_child_ids:
            # vangnet: dedup letterlijke top-level dubbel
            logger.info("recipe_normalize_dedup_dubbel", child_recipe_id=cid)
            continue
        if cid is not None:
            seen_child_ids.add(cid)
        deduped.append(ci)

    # 2. Bepaal welke top-level child_recipe_ids tenant-eigen zijn. Alleen die
    #    walken we; een vreemd id blijft staan en sneuvelt later fail-closed.
    top_level_ids = [ci.child_recipe_id for ci in deduped if ci.child_recipe_id is not None]
    if len(top_level_ids) < 2:
        # Nul of één id-dragend top-level kind -> geen onderlinge afstammeling-
        # relatie mogelijk; geen DB-walk nodig (alleen de dedup hierboven telde).
        # Houdt het gangbare één-voordeeg-recept op nul extra queries.
        return deduped

    owned_ids: set[int] = set(
        Recipe.objects.filter(pk__in=top_level_ids, tenant=tenant).values_list("id", flat=True)
    )
    if len(owned_ids) < 2:
        # Minder dan twee tenant-eigen top-level kinderen -> idem geen relatie.
        return deduped

    # 3. Afstammeling-set per tenant-eigen top-level kind (cyclus-veilig via max_depth).
    descendants_of: dict[int, set[int]] = {
        cid: {info.recipe_id for info in get_all_nested_compositions(cid)} for cid in owned_ids
    }

    # 4. Drop een top-level kind dat al afstammeling is van een ANDER top-level kind.
    result: list[ComponentInput] = []
    for ci in deduped:
        cid = ci.child_recipe_id
        if cid is not None and cid in owned_ids:
            parent_id = next(
                (other for other in owned_ids if other != cid and cid in descendants_of[other]),
                None,
            )
            if parent_id is not None:
                # vangnet: drop overbodige root-koppeling (al afstammeling van ander component)
                logger.info(
                    "recipe_normalize_drop_afstammeling",
                    child_recipe_id=cid,
                    parent_recipe_id=parent_id,
                )
                continue
        result.append(ci)

    return result
