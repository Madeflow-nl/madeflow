"""Een nieuw recept aanmaken uit de gevalideerde invoer van het receptscherm.

Eén plek voor de keuze tussen de drie aanmaakservices (alleen regels, alleen koppelingen, of
beide), zodat het aanmaak-endpoint en het voorbeeld van een nieuw recept (ADR-0027) precies
hetzelfde doen: wat de bakker tijdens het invoeren ziet, is wat aanmaken bewaart.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from recipes.services.recipe_create import (
    ComponentInput,
    controleer_naam_vrij,
    create_composed_recipe,
    create_recipe,
    create_recipe_with_components,
)

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe


def maak_recept(tenant: Tenant, vd: dict[str, Any]) -> Recipe:
    """Maak het recept uit *vd* (``RecipeCreateSerializer.validated_data``).

    Raises:
        CircularReferenceError, RecipeNestingTooDeepError, ValidationError,
        Recipe.DoesNotExist: zoals de aanmaakservices.
    """
    # audit: geen gebruikersactie - de aanmaak-view logt recipe_created; het voorbeeld maakt niets aan

    controleer_naam_vrij(tenant, vd["name"])
    category_id = vd.get("category_id")
    service_kwargs: dict[str, Any] = {
        "tenant": tenant,
        "name": vd["name"],
        # Geen stuksgewicht (R16e): de getypte grammen zijn de batch (G2), het stuk volgt eruit.
        "production_loss": vd.get("production_loss"),
        "bake_loss": vd.get("bake_loss"),
        "default_quantity": vd.get("default_quantity", 1),
        "notes": vd.get("notes", ""),
        "category_id": int(category_id) if category_id else None,
        "category_name": vd.get("category", "") or None,
        "preparation_steps": vd.get("preparation_steps") or None,
        # Per stuk gekozen (``batch_invoer`` false, besluit productowner 8 dec 5a): blijft per stuk, de
        # batch is de som van de grammen. Zonder het veld: het gedrag van vóór 5a (grammen = batch).
        "per_stuk": vd.get("batch_invoer") is False,
    }
    with transaction.atomic():
        recipe = _maak(tenant, vd, service_kwargs)
        kinderen = vd.get("modified_child_recipes") or []
        if kinderen:
            # De regels van een net aangemaakt subrecept, zoals opslaan ze bewaart (V-kindregel);
            # in dezelfde transactie: mislukt het, dan komt er geen half recept.
            from recipes.services.recipe_update import _update_modified_children

            _update_modified_children(recipe, tenant, kinderen)
    return recipe


def _maak(tenant: Tenant, vd: dict[str, Any], service_kwargs: dict[str, Any]) -> Recipe:
    """Het recept met zijn regels en koppels (de aanmaakservices)."""
    from recipes.views.recipe_crud_helpers import _parse_components, _parse_ingredients

    regels = vd.get("ingredients")
    koppels = vd.get("components")
    componenten = _parse_components(koppels) if koppels else []
    _weiger_niet_getypt(tenant, componenten)
    if regels and koppels:
        recipe = create_recipe_with_components(
            ingredients=_parse_ingredients(regels),
            components=componenten,
            **service_kwargs,
        )
    elif koppels:
        recipe = create_composed_recipe(components=componenten, **service_kwargs)
    else:
        recipe = create_recipe(
            ingredients=_parse_ingredients(regels or []),
            prep_time_hours=vd.get("prep_time_hours"),
            **service_kwargs,
        )
    # input_mode hoort niet bij de aanmaakservices: hier op het recept zelf.
    input_mode = vd.get("input_mode")
    if input_mode and recipe.input_mode != input_mode:
        recipe.input_mode = input_mode
        recipe.save(update_fields=["input_mode"])
    if vd.get("batch_invoer"):
        _per_batch(recipe)
    return recipe


def _weiger_niet_getypt(tenant: Tenant, componenten: list[ComponentInput]) -> None:
    """Een subrecept waarvan het scherm zegt dat de bakker geen getal gaf (``gewicht_getypt``
    False): weigeren zoals bij opslaan, ook als er een getal meekwam (koude blik 8 dec, punt 1).

    Raises:
        ValidationError: "Geef <naam> eerst een gewicht en sla dan op."
    """
    from recipes.services.recipe_update import _weiger_nieuwe_koppeling_zonder_hoeveelheid

    niet_getypt = [c for c in componenten if c.gewicht_getypt is False]
    if niet_getypt:
        _weiger_nieuwe_koppeling_zonder_hoeveelheid(niet_getypt, set(), tenant)


def _per_batch(recipe: Recipe) -> None:
    """Per batch bij aanmaken (R12a): ``ZetPerBatch(True)`` via ``pas_toe``; het stuk volgt uit
    de batch (V-batch).

    Raises:
        ValidationError: het deeg is niet eenduidig of de tak weigert (een variant per batch).
    """
    from django.core.exceptions import ValidationError

    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import lees_vorm
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetPerBatch
    from recipes.services.calc.schrijf import schrijf_vorm

    if recipe.batch_invoer:
        return  # de aanmaakservice maakte er al een batch van (alleen grammen, geen stuk)
    try:
        vorm = lees_vorm(recipe)
    except NietEenduidig:
        # Geen eenduidige rekenwijze (tot R7c): zoals de productieopslag, de oude weg.
        from recipes.services.recipe_update import _productie_oude_weg

        _productie_oude_weg(recipe, {"batch_invoer": True, "final_weight": None}, True)
        return
    uitkomst = pas_toe(vorm, ZetPerBatch(True))
    if isinstance(uitkomst, Geweigerd):
        raise ValidationError(uitkomst.melding)
    schrijf_vorm(recipe, uitkomst, alleen_recept=True)


def maak_uit_lijst(
    tenant: Tenant,
    getypt: list[dict[str, Any]],
    kop: dict[str, Any],
    *,
    actor: Any = None,
    request: Any = None,
    leeg_mag: bool = False,
) -> Recipe:
    """Een nieuw recept uit de lijst van het scherm (wortel W2, 10 dec 2026): een leeg recept met
    de naam uit *kop*, daarna de lijst en de kop door de gewone weg (``sla_getypt_op``, regel
    "leeg vel", met *actor* in de audit), in één transactie: bij een weigering blijft er niets.

    *leeg_mag*: het voorbeeld rekent ook een recept zonder regels; aanmaken niet.

    Raises:
        ValidationError: geen naam, de naam is in gebruik, geen regel of subrecept, of zoals
            ``sla_getypt_op``.
    """
    from django.core.exceptions import ValidationError
    from django.utils.translation import gettext as _

    from recipes.services.recept_getypt import sla_getypt_op

    naam = str(kop.get("naam") or "").strip()
    if not naam:
        raise ValidationError(_("Receptnaam is verplicht"))
    with transaction.atomic():
        recept = maak_recept(tenant, {"name": naam, "leeg_subrecept": True})
        recept = sla_getypt_op(
            recept,
            tenant,
            getypt,
            loaded_updated_at=recept.updated_at,
            kop=kop,
            actor=actor,
            request=request,
        )
        if not leeg_mag and not (recept.recipe_ingredients.exists() or recept.components.exists()):
            raise ValidationError(_("Voeg minstens één ingrediënt of subrecept toe."))
    return recept
