"""Variant maken vanaf het basisrecept (besluit productowner 7 dec 2026, "a", film recepturen).

Op het Desembrood maakt "Variant maken" een nieuw recept "Desembrood variant" met het
Desembrood als basisdeeg; de bakker voert daarna alleen zijn extra's in (een ingrediënt of een
subrecept, bijvoorbeeld gewelde rozijnen). Het basisdeeg is de rest-koppeling (geen percentage,
geen gewicht), zoals bij "Koppel aan bestaand deeg"; het stuksgewicht begint op dat van het
basisrecept en groeit met de extra's mee (``variantgewicht.py``: het basisdeeg blijft, het stuk
wordt zwaarder). Het basisrecept zelf verandert niet.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction

from recipes.constants import ComponentRole
from recipes.models import Recipe

if TYPE_CHECKING:
    from core.models import Tenant


def variant_naam(recipe: Recipe, tenant: Tenant) -> str:
    """Een vrije naam: "X variant", anders "X variant (2)", "(3)", ... (uniek per bakkerij)."""
    basis = f"{recipe.name} variant"
    bezet = set(
        Recipe.objects.filter(tenant=tenant, name__startswith=basis).values_list("name", flat=True)
    )
    naam, n = basis, 1
    while naam in bezet:
        n += 1
        naam = f"{basis} ({n})"
    return naam


def maak_variant(bron: Recipe, tenant: Tenant, *, actor: Any = None, request: Any = None) -> Recipe:
    """Nieuw recept met *bron* als basisdeeg en verder leeg; geeft het nieuwe recept.

    Productievelden (batch, stuksgewicht, aantal, verlies) en categorie komen van het
    basisrecept, zodat de variant zonder extra's precies het basisrecept afweegt. Per batch kan
    een variant op een basisdeeg niet; de variant is dan per stuk. Het basisdeeg komt erbij via
    ``pas_toe`` (``NieuwKoppel`` als rest, R13a); een bron die zelf een variant is, weigert.

    Raises:
        ValidationError: de bron is zelf een variant (V-variant-op-variant).
    """
    from django.core.exceptions import ValidationError

    from core.services.activity_log import log_activity
    from recipes.constants import Rekenwijze
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.lezen import kind_info, vorm_van
    from recipes.services.calc.pas_toe.vorm import Geweigerd, NieuwKoppel
    from recipes.services.calc.schrijf import schrijf_vorm

    with transaction.atomic():
        variant = Recipe.objects.create(
            tenant=tenant,
            name=variant_naam(bron, tenant),
            category=bron.category,
            prep_time_hours=bron.prep_time_hours,
            final_weight=bron.final_weight,
            production_loss=bron.production_loss,
            bake_loss=bron.bake_loss,
            default_quantity=bron.default_quantity,
            input_mode=bron.input_mode,
            houd_voorraad=bron.houd_voorraad,
            uitgang=bron.uitgang,
            voorraad_eenheid=bron.voorraad_eenheid,
            rekenwijze=Rekenwijze.PCT,
            batch_g=bron.batch_g,
            batch_invoer=False,
        )
        nieuw = pas_toe(
            vorm_van(variant),
            NieuwKoppel(
                kind_id=bron.pk,
                rol=ComponentRole.BASISDEEG,
                eenheid="pct",
                waarde=Decimal(0),
                kind=kind_info(bron, met_meel=True),
            ),
        )
        if isinstance(nieuw, Geweigerd):
            raise ValidationError(nieuw.melding)
        schrijf_vorm(variant, nieuw)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="recipe_created",
            target_type="recipe",
            target_id=variant.pk,
            target_label=variant.name,
            changes={"variant_van": bron.pk},
            request=request,
        )
    return variant
