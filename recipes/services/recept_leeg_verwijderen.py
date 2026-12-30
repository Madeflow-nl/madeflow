"""Een leeg, ongebruikt recept echt verwijderen (receptscherm, "+ Subrecept > Maak aan").

Recepten worden in MadeFlow gearchiveerd, niet verwijderd. Eén uitzondering: een subrecept dat
via de kiezer is aangemaakt maar nooit is opgeslagen of gevuld. Daar valt niets te bewaren; het
archief zou alleen vollopen met tikfouten en testnamen. Fail-closed: zodra het recept iets heeft
of ergens aan hangt, weigert dit en blijft archiveren de weg.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from recipes.models import Recipe

# Alles waarmee een recept inhoud of gebruik heeft; staat hier iets, dan niet verwijderen.
_GEBRUIK = (
    "recipe_ingredients",
    "components",
    "used_in",
    "products",
    "dough_pools",
    "stock_corrections",
    "versions",
)


def _in_een_versie(recipe: Recipe) -> bool:
    """Noemt een versie, proef of tussenstand van een ander recept *recipe* als subrecept?

    Een snapshot bewaart een koppeling alleen als ``child_recipe_id`` in JSON; zonder deze
    controle ging een geplande versie op zijn ingangsdatum stil niet live (koude blik).
    """
    from recipes.models_versie import RecipeVersion

    def noemt(snapshot: object) -> bool:
        koppelingen = snapshot.get("koppelingen", []) if isinstance(snapshot, dict) else []
        return any(k.get("child_recipe_id") == recipe.pk for k in koppelingen)

    for snapshot, tussen in RecipeVersion.objects.filter(tenant_id=recipe.tenant_id).values_list(
        "snapshot", "tussenstanden"
    ):
        if noemt(snapshot) or any(noemt(t.get("snapshot")) for t in tussen or []):
            return True
    return False


def is_leeg_en_ongebruikt(recipe: Recipe) -> bool:
    """Heeft *recipe* geen inhoud en geen enkele koppeling, ook niet in een versie?"""
    # audit: geen gebruikersactie - alleen lezen
    return not any(getattr(recipe, naam).exists() for naam in _GEBRUIK) and not _in_een_versie(
        recipe
    )


def verwijder_leeg_recept(recipe: Recipe, *, actor: Any = None, request: Any = None) -> None:
    """Verwijder *recipe* definitief, alleen als het leeg en ongebruikt is."""
    with transaction.atomic():
        vast = Recipe.objects.select_for_update().get(pk=recipe.pk, tenant_id=recipe.tenant_id)
        if not is_leeg_en_ongebruikt(vast):
            raise ValidationError(
                _("Dit recept heeft inhoud of wordt gebruikt; archiveer het in plaats daarvan.")
            )
        naam, pk = vast.name, vast.pk
        log_activity(
            tenant=vast.tenant,
            actor=actor,
            action="recipe_deleted_empty",
            target_type="recipe",
            target_id=pk,
            target_label=naam[:200],
            changes={},
            request=request,
        )
        vast.delete()
