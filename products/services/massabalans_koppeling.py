"""Een verkoopproduct koppelen aan een ingrediënt voor de massabalans (doorverkochte grondstof).

Een zak meel die de winkel verkoopt, heeft geen recept. Zonder koppeling blijft de ingekochte
grondstof in de massabalans als voorraad staan. Met ``Product.massabalans_ingredient`` telt de
verkoop als uitgang: aantal x ``weight_grams`` (``PLAN_MASSABALANS_DOORVERKOOP.md``).

Waarheids-contract: een koppeling mag alleen met een actief ingrediënt van dezelfde tenant, op een
product zonder eigen recept (anders zou het verbruik dubbel tellen), en nooit van een niet-bio-
product aan een bio-ingrediënt: de massabalans is SKAL-bewijs (besluit productowner 22 nov 2026, 1a).
``valideer_koppeling`` toetst een product; ``koppeling_fout`` toetst wat het productformulier wil
opslaan (de velden uit het verzoek, aangevuld met de huidige stand). De massabalans negeert een
koppeling op een product met recept als tweede laag.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _

if TYPE_CHECKING:
    from products.models import Product
    from recipes.models import Ingredient


class KoppelingFout(ValueError):
    """De koppeling mag niet; de melding is voor de bakker."""


def _is_bio(biologisch: bool, parent: Product | None) -> bool:
    return biologisch or bool(parent is not None and parent.biologisch)


def _fout(
    ingredient: Ingredient | None,
    tenant_id: int,
    *,
    heeft_recept: bool,
    is_bio: bool,
) -> str | None:
    if ingredient is None:
        return None
    if ingredient.tenant_id != tenant_id:
        return _("Onbekend ingrediënt.")
    if not ingredient.is_active:
        return _("Dit ingrediënt staat uit.")
    if heeft_recept:
        return _("Dit product heeft een recept; het telt al via het recept.")
    if ingredient.is_organic and not is_bio:
        return _(
            "Een product dat niet biologisch is, kan niet als biologische grondstof meetellen."
        )
    return None


def valideer_koppeling(product: Product, ingredient: Ingredient | None) -> None:
    """Weiger een koppeling die de massabalans zou vertekenen; ``None`` (ontkoppelen) mag altijd."""
    melding = _fout(
        ingredient,
        product.tenant_id,
        heeft_recept=bool(product.recipe_id),
        is_bio=_is_bio(product.biologisch, product.parent if product.parent_id else None),
    )
    if melding:
        raise KoppelingFout(melding)


def koppeling_fout(
    attrs: Mapping[str, Any], instance: Product | None, tenant_id: int
) -> str | None:
    """De melding voor het formulier als de koppeling na deze wijziging niet mag, anders ``None``.

    Alleen als het verzoek de koppeling zelf zet: een opgeslagen koppeling waarvan het ingrediënt
    later uitging, of een recept dat de receptimport zette, mag een gewone wijziging (uitzetten,
    foto, prijs) nooit blokkeren (koude blik 22 nov 2026). De massabalans negeert een koppeling op
    een product met recept zelf.
    """
    if "massabalans_ingredient" not in attrs:
        return None

    def stand(veld: str, standaard: Any) -> Any:
        return attrs[veld] if veld in attrs else getattr(instance, veld, standaard)

    return _fout(
        stand("massabalans_ingredient", None),
        tenant_id,
        heeft_recept=stand("recipe", None) is not None,
        is_bio=_is_bio(bool(stand("biologisch", False)), stand("parent", None)),
    )
