"""Voorbeeldrecepten van een demo opruimen zonder eigen recepten te raken.

docs/features/platform-admin.md, "Demo-data". ``remove_demo_data`` riep vroeger
``seed_recipes --clear`` aan, en dat wiste álle recepten en ingrediënten van de bakkerij
(ook bij een echte klant met een demo erbovenop, zoals De Zaaikamer met Rubens recepten).
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import ProtectedError

from core.models import Tenant
from recipes.constants import SEED_INGREDIENTS
from recipes.management.commands.seed_recipes import SEED_RECEPTNAMEN
from recipes.models import Recipe, RecipeComposition, RecipeIngredient


def ruim_voorbeeldrecepten_op(tenant: Tenant) -> int:
    """Verwijder alleen recepten uit ``seed_recipes``; geeft het aantal terug.

    Een recept telt als voorbeeld als de naam een seed-naam is én het alleen
    seed-ingrediënten gebruikt. Een voorbeeld-voordeeg dat een eigen recept gebruikt
    blijft staan (PROTECT). Ingrediënten blijven altijd staan: dezelfde naam kan ook
    eigen inkoop van de bakkerij zijn.
    """
    seed_ingredienten = {naam for naam, _, _ in SEED_INGREDIENTS}
    over = [
        r
        for r in Recipe.objects.filter(tenant=tenant, name__in=SEED_RECEPTNAMEN)
        if not RecipeIngredient.objects.filter(recipe=r)
        .exclude(ingredient__name__in=seed_ingredienten)
        .exists()
    ]
    weg = 0
    # In rondes: voorbeeldrecepten gebruiken elkaar (voordeeg in brood, voordeeg in voordeeg).
    # Wat nog door iets anders gebruikt wordt, komt een ronde later; wat een eigen recept
    # gebruikt, blijft staan.
    while over:
        nog = []
        for recept in over:
            try:
                with transaction.atomic():
                    RecipeComposition.objects.filter(parent_recipe=recept).delete()
                    recept.delete()
                weg += 1
            except ProtectedError:
                nog.append(recept)
        if len(nog) == len(over):
            break
        over = nog
    return weg
