"""Batch-afleiding: stuksgewicht uit de getypte batch-grammen (batch_invoer).

Enige bron van de formule (PLAN_BATCH_OPBRENGST, feature-doc batch-opbrengst.md):
stuksgewicht na bakken = batch-grammen / verliesfactor / default_quantity.
Bewust een eigen kleine module: recipe_update.py zit boven de omvang-guidance.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from recipes.services.calc.verlies import verliesfactor
from recipes.services.recipe_calc import resolve_recipe_loss

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from recipes.models import Recipe

_Q01 = Decimal("0.01")
_Q_EXACT = Decimal("0.000001")


def derive_final_weight(recipe: Recipe) -> Decimal:
    """Leid het stuksgewicht (final_weight, na bakken) af uit de batch-grammen.

    Waarheids-contract:
    - Batch-grammen = som van ``recipe_ingredients.amount_grams`` plus
      ``components.amount_grams`` (exact de som die de structuur toont).
    - Verliesfactor = 1 / ((1 - productieverlies%) * (1 - bakverlies%)), met de
      cascade uit ``resolve_recipe_loss`` (recept-override -> tenant -> 0);
      de engine vermenigvuldigt hiermee, dus de afleiding deelt terug.
    - Resultaat is gekwantiseerd op 2 decimalen (ROUND_HALF_UP).

    Fail-closed: pct-only of grammen-loos recept (som <= 0), een onderdeel
    zonder koppel-gewicht (zou stil als 0 meetellen) en een opbrengst
    < 1 geven ``ValidationError``; er wordt nooit een stuksgewicht 0 afgeleid.
    Ook na de kwantisatie: een absurd grote opbrengst die naar 0,00 zou
    afronden wordt geweigerd (COMMIT_6-misbruikscenario), zodat geen enkele
    caller blind een final_weight=0 recept kan opslaan.
    """
    opbrengst = recipe.default_quantity or 0
    if opbrengst < 1:
        raise ValidationError(_("Batch-opbrengst (default_quantity) moet minimaal 1 zijn."))

    # Een onderdeel zonder koppel-gewicht telt als 0 en zou de batch stil te
    # laag maken (in pct-modus reist het aandeel als percentage mee, niet als
    # gram). Fail-closed weigeren i.p.v. een half deeg afleiden.
    onderdeel_zonder_gewicht = recipe.components.filter(amount_grams__isnull=True).first()
    if onderdeel_zonder_gewicht is not None:
        raise ValidationError(
            _("Batch-invoer vereist een gewicht op elk onderdeel; '%(naam)s' heeft er geen.")
            % {"naam": onderdeel_zonder_gewicht.child_recipe.name}
        )

    eigen = recipe.recipe_ingredients.aggregate(som=Sum("amount_grams"))["som"] or Decimal("0")
    componenten = recipe.components.aggregate(som=Sum("amount_grams"))["som"] or Decimal("0")
    batch_grammen = eigen + componenten
    if batch_grammen <= 0:
        raise ValidationError(
            _("Batch-invoer vereist getypte grammen; dit recept heeft geen gram-regels.")
        )

    production_loss, bake_loss = resolve_recipe_loss(recipe)
    return stuksgewicht_uit(batch_grammen, verliesfactor(production_loss, bake_loss), opbrengst)


def stuksgewicht_uit(batch_grammen: Decimal, verliesfactor: Decimal, opbrengst: int) -> Decimal:
    """De enige formule: batch / verliesfactor / opbrengst, op 0,01 g (ROUND_HALF_UP).

    Ook gebruikt door ``pas_toe`` (zonder database). Fail-closed: nooit een stuksgewicht 0.

    Raises:
        ValidationError: opbrengst kleiner dan 1, of een uitkomst die naar 0 afrondt.
    """
    if opbrengst < 1:
        raise ValidationError(_("Batch-opbrengst (default_quantity) moet minimaal 1 zijn."))
    stuksgewicht = (batch_grammen / verliesfactor / Decimal(opbrengst)).quantize(
        _Q01, rounding=ROUND_HALF_UP
    )
    if stuksgewicht <= 0:
        raise ValidationError(
            _(
                "Afgeleid stuksgewicht rondt af naar 0 - "
                "de opbrengst is te groot voor de batch-grammen."
            )
        )
    return stuksgewicht


def telt_als_variant(product: Any, recipe: Recipe) -> bool:
    """Is *product* voor de batchregel een variant onder *recipe*?

    Ja als het een ouder heeft (ook met een eigen recept) of het recept van zijn ouder leent. Eén
    plek voor het werkvel, het blok en het productgewicht: het werkvel telde een variant met een
    eigen batchrecept als variant (per stuk), het scherm niet (hele batches); koude blik 6 dec
    2026, laag 4. Het werkvel is de maat: dat blijft rekenen zoals op main.
    """
    return product.parent_id is not None or product.recipe_id != recipe.pk


def regel_hele_batches(recipe: Recipe, product: Any, *, andere: int) -> bool:
    """De regel die ``kies_hele_batches`` één keer toepast (bij koppelen, stuks per batch of per
    batch zetten); het werkvel en het scherm lezen daarna alleen ``Product.hele_batches``.

    Met een eigen aantal (``Product.stuks_per_batch``): ja, onder elk recept per batch, ook voor
    een variant en naast andere producten (PLAN_RECEPT_STUK_OF_BATCH, besluiten 1a en 3a). Zonder
    eigen aantal alleen een product zelf (geen variant) dat het enige gekoppelde product is
    (*andere* == 0). Anders rekende elk product met het stuksgewicht van het recept in hele batches
    (Kokosmakroon: 13.639 g in plaats van 1.863 g; koude blik 5 dec 2026).
    """
    if not recipe.batch_invoer:
        return False
    if product.stuks_per_batch is not None:
        return True
    return not telt_als_variant(product, recipe) and andere == 0


def plant_hele_batches(recipe: Recipe, product: Any) -> bool:
    """Rekent *product* in hele batches van *recipe*, of per stuk met zijn eigen gewicht?

    Eén regel voor het werkvel (``production/services/batch_preparation.py``), het blok "Wat
    maak je per keer" (``recipes/services/rekenblad_producten.py``) en het productgewicht: de
    vastgelegde keuze van het product (``Product.hele_batches``, COMMIT_R14a), alleen bij een
    recept per batch. Geen telling van de dag of van de gekoppelde producten meer.
    """
    return bool(recipe.batch_invoer and product.hele_batches)


def gebakken_per_batch(recipe: Recipe) -> Decimal | None:
    """Wat één batch van *recipe* na het bakken weegt: ``batch_g`` / verliesfactor (R16f).

    De batch is de waarheid; het stuksgewicht van het recept leest de rekenkern niet meer. Een
    opgeslagen recept zonder ``batch_g`` (nog niet gevuld) krijgt de batch van het scherm
    (``bereken.standaardbatch_g``). None zonder batch.
    """
    batch = recipe.batch_g
    if (batch is None or batch <= 0) and recipe.pk is not None:
        from recipes.services.calc.bereken import standaardbatch_g  # kringimport

        batch = standaardbatch_g(recipe)
    if batch is None or batch <= 0:
        return None
    productie, bak = resolve_recipe_loss(recipe)
    return Decimal(batch) / verliesfactor(productie, bak)


def stuk_uit_gebakken(
    gebakken: Decimal | None, opbrengst: int, stuks: int | None, *, exact: bool = False
) -> Decimal:
    """Eén stuk van een batch die *gebakken* gram weegt, als er *stuks* (leeg = *opbrengst*) uit
    gaan: op 0,01 g, of met ``exact`` op 0,000001 g (de rekenmotor: een batch geeft zo precies
    de batch terug).

    Raises:
        ValueError: geen batch, geen aantal op het recept, of *stuks* kleiner dan 1.
    """
    if gebakken is None or gebakken <= 0:
        raise ValueError("recept zonder batch")
    if opbrengst < 1:
        raise ValueError("recept zonder aantal per batch")
    deler = opbrengst if stuks is None else stuks
    if deler < 1:
        raise ValueError("stuks per batch moet minimaal 1 zijn")
    return (gebakken / Decimal(deler)).quantize(_Q_EXACT if exact else _Q01, rounding=ROUND_HALF_UP)


def stuksgewicht_per_batch(recipe: Recipe, stuks: int | None, *, exact: bool = False) -> Decimal:
    """Het stuksgewicht van een product dat *stuks* per batch uit dit recept haalt.

    ``batch_g`` / verliesfactor / *stuks* (R16f); *stuks* leeg = het aantal van het recept. Op
    0,01 g, of met ``exact`` op 0,000001 g voor de rekenmotor (``stuk_uit_gebakken``).

    Raises:
        ValueError: geen batch of aantal op het recept, of *stuks* kleiner dan 1.
    """
    return stuk_uit_gebakken(
        gebakken_per_batch(recipe), recipe.default_quantity or 0, stuks, exact=exact
    )


def _stuk_oude_weg(recept: Recipe) -> Decimal | None:
    """Een deeg dat niet eenduidig is (tot R7c): het stuk uit ``batch_g``, anders uit de
    opgeslagen grammen; leeg als het niet af te leiden is."""
    try:
        if not recept.batch_g:
            return derive_final_weight(recept)
        productie, bak = resolve_recipe_loss(recept)
        return stuksgewicht_uit(
            recept.batch_g, verliesfactor(productie, bak), recept.default_quantity or 0
        )
    except ValidationError:
        return None


def herleid_batch_stuksgewichten(
    tenant: Tenant,
    recipe_ids: Sequence[int] | None = None,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> list[str]:
    """Reken het opgeslagen stuksgewicht van batchrecepten opnieuw uit.

    Nodig zodra het verlies verandert zonder dat het recept zelf wordt opgeslagen:
    een verliesreset of een nieuwe bakkerijstandaard (PLAN_RECEPT_VERSIES
    COMMIT_A2). Anders blijft bijvoorbeeld 86,96 g staan waar na 0% verlies 100 g
    hoort.

    Fail-closed: alleen recepten van *tenant*; een batchrecept zonder batch blijft
    ongewijzigd in plaats van op 0 te vallen. Via ``stuk_volgt`` en ``schrijf_vorm``
    (R13c); de aanroeper draait dit in dezelfde transactie als de verlieswijziging.
    Registreert de gewijzigde recepten in de audit trail.

    Returns:
        Namen van de recepten waarvan het stuksgewicht veranderde.
    """
    from recipes.models import Recipe
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import lees_vorm
    from recipes.services.calc.pas_toe.stuk import stuk_volgt
    from recipes.services.calc.schrijf import schrijf_vorm
    from recipes.services.productgewicht import (  # kringimport
        afleidstand,
        zet_productgewichten,
    )

    recepten = Recipe.objects.for_tenant(tenant).filter(batch_invoer=True)
    if recipe_ids is not None:
        recepten = recepten.filter(pk__in=list(recipe_ids))

    gewijzigd: dict[str, list[str]] = {}
    for recept in recepten.select_related("tenant"):
        # R13c: dezelfde regel als ``pas_toe`` (G6, per batch volgt het stuk uit de batch).
        nieuw = None
        try:
            if recept.batch_g:
                nieuw = stuk_volgt(lees_vorm(recept))
        except NietEenduidig:
            nieuw = None
        # Zonder batch (aangemaakt na R3, tot R11a) of niet eenduidig: uit de grammen, zoals voorheen.
        stuk = nieuw.stuk if nieuw is not None else _stuk_oude_weg(recept)
        if stuk is None or stuk == recept.final_weight:
            continue  # niet af te leiden: blijft staan in plaats van op 0 te vallen
        gewijzigd[recept.name] = [str(recept.final_weight), str(stuk)]
        # Het vorige afgeleide stuk is het opgeslagen getal: het verlies is al gewijzigd.
        vorig = afleidstand(recept, stuk=recept.final_weight)
        if nieuw is not None:
            schrijf_vorm(recept, nieuw, alleen_recept=True)
        else:
            recept.final_weight = stuk
            recept.save(update_fields=["final_weight", "updated_at"])
        zet_productgewichten(recept, vorig=vorig, actor=actor, request=request)

    if gewijzigd:
        log_activity(
            tenant=tenant,
            actor=actor,
            action="recipe_batch_weight_rederived",
            target_type="recipe",
            # Vast label (veld max 200 tekens); de namen staan in changes.
            target_label=f"Stuksgewicht opnieuw berekend voor {len(gewijzigd)} batchrecept(en)",
            changes=gewijzigd,
            request=request,
        )
    return sorted(gewijzigd)
