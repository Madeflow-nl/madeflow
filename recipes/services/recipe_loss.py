"""Verlies-override detectie + bulk-reset (modal-backend, C3).

Twee taken rond het per-recept verlies-override:

* ``find_deviating_recipes`` (read-side): welke actieve recepten hebben een
  eigen productie-/bakverlies dat afwijkt van de tenant-standaard. Voedt de
  modal-context op de Recepturen-instellingen.
* ``reset_recipe_loss_to_default`` (mutatie, fail-closed): wist voor de
  aangevinkte recepten beide overrides, zodat ze de tenant-standaard volgen.

De cascade zelf (override -> tenant-default -> 0) leeft in
``recipes/services/recipe_calc.py::resolve_recipe_loss``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from django.db.models import Q

from core.services.activity_log import log_activity
from recipes.models import Recipe

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


class DeviatingRecipe(TypedDict):
    """Eén afwijkend recept voor de modal-context (diff: eigen waarde -> standaard)."""

    id: int
    naam: str
    production_loss: Decimal | None
    bake_loss: Decimal | None


def find_deviating_recipes(tenant: Tenant) -> list[DeviatingRecipe]:
    """Actieve recepten met een verlies-override die afwijkt van de tenant-standaard.

    Per veld telt een afwijking alleen als de override gezet is EN verschilt van
    de huidige default van dat veld (een override gelijk aan de standaard is
    redundant en hoort niet in de modal). Eén tenant-gescopte query met een
    Q-voorfilter; de != default-verfijning gebeurt in Python (geen N+1).
    """
    recipes = (
        Recipe.objects.for_tenant(tenant)
        .filter(is_active=True)
        .filter(Q(production_loss__isnull=False) | Q(bake_loss__isnull=False))
        .only("id", "name", "production_loss", "bake_loss")
        .order_by("name")
    )
    deviating: list[DeviatingRecipe] = []
    for recipe in recipes:
        prod_dev = (
            recipe.production_loss is not None
            and recipe.production_loss != tenant.default_production_loss
        )
        bake_dev = recipe.bake_loss is not None and recipe.bake_loss != tenant.default_bake_loss
        if prod_dev or bake_dev:
            deviating.append(
                {
                    "id": recipe.id,
                    "naam": recipe.name,
                    "production_loss": recipe.production_loss,
                    "bake_loss": recipe.bake_loss,
                }
            )
    return deviating


def reset_recipe_loss_to_default(
    tenant: Tenant,
    recipe_ids: Sequence[int],
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> list[str]:
    """Wis beide verlies-overrides voor de opgegeven recepten (volg voortaan de standaard).

    Fail-closed vangnet achter de Form-buitendeur: alleen recepten van *tenant*
    die een eigen instelling HEBBEN worden gewist; cross-tenant ids of recepten
    zonder override worden genegeerd. We checken hier bewust NIET of de override
    van de huidige standaard afwijkt: het vinkje in de modal betekent "wis mijn
    eigen instelling, volg voortaan de standaard", ook als de override nu
    toevallig gelijk is aan de net-gewijzigde standaard (anders blijft de override
    stilletjes staan en wijkt het recept later opnieuw af). Registreert de
    bulk-actie in de audit trail met de geraakte recept-namen.

    Returns:
        De namen van de daadwerkelijk teruggezette recepten (lege lijst = niets gemuteerd).
    """
    if not recipe_ids:
        return []

    from django.core.exceptions import ValidationError

    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import lees_vorm
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetVerlies
    from recipes.services.calc.schrijf import schrijf_vorm
    from recipes.services.productgewicht import afleidstand, zet_productgewichten

    recipes = (
        Recipe.objects.for_tenant(tenant)
        .filter(id__in=recipe_ids)
        .filter(Q(production_loss__isnull=False) | Q(bake_loss__isnull=False))
        .select_related("tenant")
    )
    reset_names: list[str] = []
    # R13c: "volgt de standaard" via ``pas_toe`` (G6: de batch blijft, het stuk volgt) en de
    # schrijver; de aanroeper draait dit in één transactie met het opslaan van de standaard.
    for recipe in recipes:
        vorig = afleidstand(recipe)
        try:
            nieuw = pas_toe(lees_vorm(recipe), ZetVerlies(None, None))
        except NietEenduidig:
            # Een deeg dat niet eenduidig is (tot R7c): alleen het verlies, zoals vóór R13c.
            recipe.production_loss = recipe.bake_loss = None
            recipe.save(update_fields=["production_loss", "bake_loss", "updated_at"])
            reset_names.append(recipe.name)
            continue
        if isinstance(nieuw, Geweigerd):
            raise ValidationError(nieuw.melding)
        schrijf_vorm(recipe, nieuw, alleen_recept=True)
        if recipe.batch_invoer:
            zet_productgewichten(recipe, vorig=vorig, actor=actor, request=request)
        reset_names.append(recipe.name)

    if reset_names:
        log_activity(
            tenant=tenant,
            actor=actor,
            action="recipe_loss_reset",
            target_type="tenant",
            target_id=tenant.pk,
            target_label=f"Verlies-standaard toegepast op {len(reset_names)} recept(en)",
            changes={"recepten": reset_names},
            request=request,
        )
    return reset_names
