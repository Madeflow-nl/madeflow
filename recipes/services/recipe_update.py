"""
Recipe update service.

Handles updating existing recipes with ingredients, components, and preparation steps.
All mutations happen within a single database transaction.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.logging import get_logger
from core.models import Tenant
from core.services.activity_log import log_activity
from recipes.constants import IngredientCategory
from recipes.models import (
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.batch_yield import derive_final_weight
from recipes.services.calc.schrijf import (
    GewensteRegel,
    GewenstKoppel,
    behoud_invoerstand,
    schrijf_koppels,
    schrijf_regels,
)
from recipes.services.ingredient_crud import get_or_create_ingredient
from recipes.services.productgewicht import afleidstand, zet_productgewichten
from recipes.services.recipe_components_normalize import (
    apply_derived_percentages,
    normalize_components,
)
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    _validate_flour_percentages,
    create_recipe,
    create_recipe_with_components,
    enforce_nesting_depth_cap,
    save_preparation_steps,
    validate_no_circular_ref,
)

logger = get_logger(__name__)


def _recreate_ingredients(
    recipe: Recipe,
    tenant: Tenant,
    ingredient_inputs: list[IngredientInput],
    flour_grams: Decimal | None = None,
) -> None:
    """Breng de ingrediëntregels in de vorm van de invoer; alleen het verschil wordt geschreven
    (`schrijf_regels`, ADR-0027). Een lege invoer verwijdert alle regels.

    Vult ontbrekende percentages aan uit grammen (zelfde afleiding als create),
    zodat een gram-only ingredient in een pct-recept niet stil wegvalt.
    """
    apply_derived_percentages(
        ingredient_inputs, flour_grams, context=f"recept {recipe.id} ingredienten"
    )

    gewenst: list[GewensteRegel] = []
    for ing_input in ingredient_inputs:
        ingredient, _created = get_or_create_ingredient(tenant, ing_input.ingredient_name)
        if ing_input.is_flour is not None:
            is_flour = ing_input.is_flour
        else:
            is_flour = ingredient.category == IngredientCategory.BLOEM

        gewenst.append(
            GewensteRegel(
                ingredient_id=ingredient.pk,
                percentage=ing_input.percentage,
                amount_grams=ing_input.amount_grams,
                input_mode=ing_input.input_mode,
                is_flour=is_flour,
                is_weekwater=ing_input.is_weekwater,
                display_order=ing_input.display_order,
            )
        )
    schrijf_regels(recipe, behoud_invoerstand(recipe, gewenst))


def structuur_ongewijzigd(
    recipe: Recipe,
    tenant: Tenant,
    ingredient_inputs: list[IngredientInput],
    component_inputs: list[ComponentInput],
    basis: Any = None,
) -> bool:
    """Beschrijft de invoer precies de regels en koppelingen die er al staan?

    ``basis`` (R14e): de rijen van een open proef in het geheugen (``voorbeeld_geheugen.Basis``)
    in plaats van de tabellen.

    Dan hoeft er niets geschreven te worden, en mag er ook niets afgeleid worden: de opslag
    vult anders bij een regel of koppeling met alleen grammen een percentage in, ook als
    niemand iets wijzigde (bij een koppeling verandert dat wat productie afweegt). Vergeleken
    wordt vóór elke afleiding. `input_mode` per regel telt niet mee (dat is geen hoeveelheid);
    de meel- en weekwatervlag, rol en hoofddeegvlag wel, en de volgorde ook, behalve dat meel
    bovenaan zetten (wat het scherm altijd doet) geen wijziging is.
    """
    return _regels_ongewijzigd(
        recipe, ingredient_inputs, basis.regels if basis else None
    ) and _koppels_ongewijzigd(recipe, component_inputs, basis.koppels if basis else None)


def _regels_ongewijzigd(
    recipe: Recipe, ingredient_inputs: list[IngredientInput], basis: list[Any] | None = None
) -> bool:
    rijen = (
        list(basis)
        if basis is not None
        else list(
            RecipeIngredient.objects.filter(recipe=recipe)
            .select_related("ingredient")
            .order_by("display_order", "pk")
        )
    )
    if len(rijen) != len(ingredient_inputs):
        return False
    # Het scherm toont meel bovenaan en nummert de regels zo bij elke opslag. Dat is geen
    # wijziging van de bakker: vergelijk beide kanten in die volgorde (meel eerst, verder de
    # opgeslagen volgorde). Een regel die de bakker echt versleept, blijft een wijziging.
    rijen.sort(key=lambda r: (not r.is_flour, r.display_order, r.pk))
    meel_namen = {r.ingredient.name.casefold() for r in rijen if r.is_flour}

    def is_meel(invoer: IngredientInput) -> bool:
        if invoer.is_flour is not None:
            return invoer.is_flour
        return invoer.ingredient_name.strip().casefold() in meel_namen

    geordend = sorted(ingredient_inputs, key=lambda i: (not is_meel(i), i.display_order))
    return all(_zelfde_regel(rij, invoer) for rij, invoer in zip(rijen, geordend, strict=True))


def _zelfde_regel(rij: RecipeIngredient, invoer: IngredientInput) -> bool:
    if rij.ingredient.name.casefold() != invoer.ingredient_name.strip().casefold():
        return False
    if invoer.is_flour is not None and invoer.is_flour != rij.is_flour:
        return False
    if invoer.is_weekwater != rij.is_weekwater:
        return False
    return _zelfde_hoeveelheid(RecipeIngredient, rij, invoer)


def _koppels_ongewijzigd(
    recipe: Recipe, component_inputs: list[ComponentInput], basis: list[Any] | None = None
) -> bool:
    koppelingen = {
        k.child_recipe_id: k
        for k in (
            basis if basis is not None else RecipeComposition.objects.filter(parent_recipe=recipe)
        )
    }
    if len(koppelingen) != len(component_inputs):
        return False
    volgorde = [k.child_recipe_id for k in sorted(koppelingen.values(), key=_koppelvolgorde)]
    invoer_volgorde = [c.child_recipe_id for c in sorted(component_inputs, key=_invoervolgorde)]
    if volgorde != invoer_volgorde:
        return False
    return all(_zelfde_koppel(koppelingen[c.child_recipe_id or 0], c) for c in component_inputs)


def _zelfde_koppel(koppeling: RecipeComposition, comp: ComponentInput) -> bool:
    if comp.new_recipe_data is not None or comp.role != koppeling.role:
        return False
    if (
        comp.is_main_dough_ingredient is not None
        and bool(comp.is_main_dough_ingredient) != koppeling.is_main_dough_ingredient
    ):
        return False
    return _zelfde_hoeveelheid(RecipeComposition, koppeling, comp)


def _koppelvolgorde(koppeling: RecipeComposition) -> tuple[int, int]:
    return (koppeling.display_order, koppeling.pk)


def _invoervolgorde(comp: ComponentInput) -> int:
    return comp.display_order


def _zelfde_hoeveelheid(model: Any, rij: Any, invoer: Any) -> bool:
    """Beschrijft de invoer dezelfde hoeveelheid als de rij?

    Het gewicht moet gelijk zijn. Het percentage ook, behalve als de invoer er geen meestuurt
    en het gewicht wel: het scherm stuurt een onaangeraakte regel of koppeling in een
    gramrecept soms alleen als gewicht terug, en het percentage dat er al stond is daarvan
    afgeleid.
    """
    from recipes.services.calc.schrijf import zelfde_getal

    if not zelfde_getal(model, "amount_grams", rij.amount_grams, invoer.amount_grams):
        return False
    if invoer.percentage is None and invoer.amount_grams is not None:
        return True
    return zelfde_getal(model, "percentage", rij.percentage, invoer.percentage)


def gekoppelde_subrecepten(recipe: Recipe) -> set[int]:
    """De subrecepten die nu aan *recipe* gekoppeld zijn (vóór een opslag lezen)."""
    return set(
        RecipeComposition.objects.filter(parent_recipe=recipe).values_list(
            "child_recipe_id", flat=True
        )
    )


def vorige_hoofddeegvlaggen(recipe: Recipe) -> dict[int, bool]:
    """Per gekoppeld subrecept de vlag "is hoofddeeg" zoals die nu staat (vóór een opslag lezen)."""
    # audit: geen gebruikersactie - alleen lezen
    return dict(
        RecipeComposition.objects.filter(parent_recipe=recipe).values_list(
            "child_recipe_id", "is_main_dough_ingredient"
        )
    )


def _weiger_nieuwe_koppeling_zonder_hoeveelheid(
    component_inputs: list[ComponentInput], al_gekoppeld: set[int], tenant: Tenant
) -> None:
    """Een nieuw gekoppeld subrecept moet een gewicht of percentage hebben.

    Zonder hoeveelheid rekent de engine met het hele subrecept (vangnet in
    calc.engine._resolve_target), en dat is bij een nieuwe koppeling nooit bedoeld:
    een soaker van 2 kg in een stol van 851 g (testbakkerij, 26 nov 2026). Bestaande
    koppelingen zonder hoeveelheid blijven werken; het basisdeeg is altijd de rest.

    Zegt het scherm dat het getal niet van de bakker komt (``gewicht_getypt`` False), dan telt
    het niet: het scherm verzon de som van de regels van een net gekozen subrecept (Poolish
    1001 g, of 200,2 % van het meel; koude blik 8 dec 2026, punt 1).
    """
    for ci in component_inputs:
        if ci.role == "basisdeeg" or ci.child_recipe_id is None:
            continue
        if ci.child_recipe_id in al_gekoppeld:
            continue
        geen_getal = ci.percentage is None and ci.amount_grams is None
        if geen_getal or ci.gewicht_getypt is False:
            naam = (
                Recipe.objects.filter(pk=ci.child_recipe_id, tenant=tenant)
                .values_list("name", flat=True)
                .first()
            )
            raise ValidationError(
                _("Geef %(naam)s eerst een gewicht en sla dan op.") % {"naam": naam or "?"}
            )


def _recreate_components(
    recipe: Recipe,
    tenant: Tenant,
    component_inputs: list[ComponentInput],
    flour_grams: Decimal | None = None,
    al_gekoppeld: set[int] | None = None,
    *,
    weiger_zonder_hoeveelheid: bool = False,
    vorige_vlaggen: dict[int, bool] | None = None,
    alles_afleiden: bool = False,
) -> None:
    """Breng de koppelingen in de vorm van de invoer; alleen het verschil wordt geschreven
    (`schrijf_koppels`, ADR-0027). Een lege invoer verwijdert alle koppelingen.

    ``al_gekoppeld``: de subrecepten die vóór deze opslag al gekoppeld waren (de aanroeper
    wist de koppelingen soms eerst); zonder wordt de huidige stand gelezen.
    ``vorige_vlaggen``: de hoofddeegvlag per subrecept van vóór deze opslag; een koppeling die
    de vlag niet meestuurt (None) houdt die waarde, een nieuwe koppeling wordt False.
    ``weiger_zonder_hoeveelheid``: alleen voor invoer van de bakker (schermopslag, proefinvoer).
    Herstel van een snapshot of een eigen kopie zet terug wat er was en weigert niets.

    Inline new_recipe_data met eigen `components` worden recursief opgebouwd
    via create_recipe_with_components, zodat structure-update dezelfde
    diepte ondersteunt als create.

    Vult ontbrekende percentages aan uit grammen (zelfde afleiding als create),
    zodat een gram-only onderdeel in een pct-recept meeschaalt i.p.v. rauw mee
    te tellen.
    """
    enforce_nesting_depth_cap(component_inputs)
    # Server-vangnet: laat overbodige/dubbele top-level subrecept-koppelingen stil vallen.
    component_inputs = normalize_components(component_inputs, tenant)

    if al_gekoppeld is None:
        al_gekoppeld = gekoppelde_subrecepten(recipe)
    if vorige_vlaggen is None:
        vorige_vlaggen = vorige_hoofddeegvlaggen(recipe)

    # Een koppeling die alleen als gewicht is opgeslagen en zo terugkomt, blijft een gewicht:
    # een wijziging elders in het recept maakt er niet stil een percentage van (ADR-0027; dat
    # veranderde wat productie afweegt). Het herstelcommando leidt bewust wel alles af.
    blijft_gewicht = set() if alles_afleiden else _onaangeraakt_op_gewicht(recipe, component_inputs)

    apply_derived_percentages(
        component_inputs, flour_grams, context=f"recept {recipe.id} onderdelen"
    )
    for comp_input in component_inputs:
        if comp_input.child_recipe_id in blijft_gewicht:
            comp_input.percentage = None

    gewenst: list[GewenstKoppel] = []
    for comp_input in component_inputs:
        if comp_input.child_recipe_id:
            validate_no_circular_ref(recipe.id, comp_input.child_recipe_id, tenant)
            child_recipe = Recipe.objects.get(pk=comp_input.child_recipe_id, tenant=tenant)
        elif comp_input.new_recipe_data:
            nrd = comp_input.new_recipe_data
            if Recipe.objects.filter(tenant=tenant, name__iexact=nrd.name).exists():
                raise ValidationError(f"Recipe with name '{nrd.name}' already exists")
            if nrd.components:
                child_recipe = create_recipe_with_components(
                    tenant=tenant,
                    name=nrd.name,
                    ingredients=nrd.ingredients,
                    components=nrd.components,
                    prep_time_hours=nrd.prep_time_hours,
                )
            else:
                child_recipe = create_recipe(
                    tenant=tenant,
                    name=nrd.name,
                    ingredients=nrd.ingredients,
                    prep_time_hours=nrd.prep_time_hours,
                )
            if nrd.preparation_steps:
                save_preparation_steps(child_recipe, nrd.preparation_steps)
        else:
            continue

        gewenst.append(
            GewenstKoppel(
                child_recipe_id=child_recipe.pk,
                role=comp_input.role,
                # Een basisdeeg is nooit hoofddeeg, ook niet bij herstel van een oude snapshot
                # (zelfde regel als recipe_create._create_composition; ADR-0023).
                is_main_dough_ingredient=(
                    bool(
                        vorige_vlaggen.get(child_recipe.pk, False)
                        if comp_input.is_main_dough_ingredient is None
                        else comp_input.is_main_dough_ingredient
                    )
                    and comp_input.role != "basisdeeg"
                ),
                amount_grams=comp_input.amount_grams,
                percentage=comp_input.percentage,
                display_order=comp_input.display_order,
            )
        )
    schrijf_koppels(recipe, gewenst)

    # Na de cyclus- en tenantcontrole per koppeling: die fouten gaan voor.
    if weiger_zonder_hoeveelheid:
        _weiger_nieuwe_koppeling_zonder_hoeveelheid(component_inputs, al_gekoppeld, tenant)


def _onaangeraakt_op_gewicht(recipe: Recipe, component_inputs: list[ComponentInput]) -> set[int]:
    """De subrecepten waarvan de koppeling alleen een gewicht draagt, in de database en in de
    invoer, en waarvan dat gewicht gelijk is."""
    from recipes.services.calc.schrijf import zelfde_getal

    opgeslagen = {
        k.child_recipe_id: k
        for k in RecipeComposition.objects.filter(
            parent_recipe=recipe, percentage__isnull=True, amount_grams__isnull=False
        )
    }
    uit: set[int] = set()
    for comp in component_inputs:
        koppeling = opgeslagen.get(comp.child_recipe_id or 0)
        if (
            koppeling is not None
            and comp.percentage is None
            and zelfde_getal(
                RecipeComposition, "amount_grams", koppeling.amount_grams, comp.amount_grams
            )
        ):
            uit.add(koppeling.child_recipe_id)
    return uit


def _validate_modified_child_flour(child_recipe: Recipe, ingredients: list[dict[str, Any]]) -> None:
    """Bloem=100%-invariant op het update-pad, gelijk aan create (vangnet).

    Mapt de rauwe dicts naar IngredientInput met het input_mode van het
    kind-recept, zodat `_validate_flour_percentages` exact dezelfde regel
    en foutmelding hanteert als het create-pad. Gram-mode kinderen hebben
    geen pct-rijen en passeren dus ongemoeid (zelfde semantiek als create).
    """
    from recipes.services.recipe_create import IngredientInput

    inputs: list[IngredientInput] = []
    for ing_data in ingredients:
        name = (ing_data.get("ingredient_name") or "").strip()
        pct = ing_data.get("percentage")
        grams = ing_data.get("amount_grams")
        inputs.append(
            IngredientInput(
                ingredient_name=name,
                percentage=Decimal(str(pct)) if pct not in (None, "") else None,
                amount_grams=Decimal(str(grams)) if grams not in (None, "") else None,
                input_mode=child_recipe.input_mode,
                is_flour=ing_data.get("is_flour"),
            )
        )
    _validate_flour_percentages(inputs)


def _update_modified_children(
    recipe: Recipe,
    tenant: Tenant,
    modified_children: list[dict[str, Any]],
    *,
    gedeeld_toegestaan: bool = False,
) -> None:
    """Regels en bereiding van bestaande subrecepten, gewijzigd in de ouder (V-kindregel via
    ``pas_toe``, ``productie.sla_kindregel_op``). Een gedeeld subrecept alleen in een proef."""
    from recipes.services.calc.pas_toe.productie import sla_kindregel_op

    for child_data in modified_children:
        child_recipe_id: int = child_data["recipe_id"]

        try:
            composition = RecipeComposition.objects.get(
                parent_recipe=recipe,
                child_recipe_id=child_recipe_id,
            )
        except RecipeComposition.DoesNotExist as err:
            raise ValidationError(
                f"Recipe {child_recipe_id} is not a child of recipe {recipe.id}"
            ) from err

        child_recipe = composition.child_recipe

        if child_recipe.tenant_id != recipe.tenant_id:
            raise ValidationError("Tenant mismatch on child recipe")

        # Zelfde bloem-invariant als create (service-vangnet), vóór er iets geschreven wordt.
        _validate_modified_child_flour(child_recipe, child_data["ingredients"])

        gewijzigd = sla_kindregel_op(
            recipe,
            child_recipe,
            tenant,
            child_data["ingredients"],
            gedeeld_toegestaan=gedeeld_toegestaan,
        )

        if "preparation_steps" in child_data:
            save_preparation_steps(child_recipe, child_data["preparation_steps"] or [])
            gewijzigd = True

        if gewijzigd:
            # Stale-write-guard: de inhoud van het kind is gewijzigd, dus zijn updated_at moet
            # mee, anders ziet het eigen scherm van het kind deze wijziging niet.
            child_recipe.refresh_from_db()
            child_recipe.save(update_fields=["updated_at"])


def _productie_oude_weg(recipe: Recipe, velden: dict[str, Any], effectief_batch: bool) -> None:
    """Een deeg dat niet eenduidig is (geen rekenwijze, tot R7c): de velden zelf, het stuk
    afgeleid bij per batch, de batch gelijk aan wat het scherm daarna toont."""
    from recipes.services.calc.batch_vullen import vul_batch_g
    from recipes.services.productgewicht import kies_bij_per_batch

    was_per_batch = recipe.batch_invoer
    for veld, waarde in velden.items():
        setattr(recipe, veld, waarde)
    if effectief_batch:
        recipe.final_weight = derive_final_weight(recipe)
    recipe.clean()
    recipe.save()
    if recipe.batch_invoer and not was_per_batch:
        kies_bij_per_batch(recipe)  # de regel één keer per gekoppeld product (R14a)
    if recipe.batch_g is not None:
        Recipe.objects.filter(pk=recipe.pk, tenant_id=recipe.tenant_id).update(batch_g=None)
        recipe.batch_g = None
        vul_batch_g(recipe)


def productievelden(
    recipe: Recipe, provided: dict[str, Any], verlies_standaard: tuple[bool, bool]
) -> dict[str, Any]:
    """De meegegeven productievelden (niet-None), gecontroleerd zoals de productieopslag (en het
    voorbeeld in het geheugen, R14d) ze weigert.

    Raises:
        ValidationError: geen enkel veld of een aantal onder 1.
    """
    non_none = {k: v for k, v in provided.items() if v is not None}
    if not non_none and not any(verlies_standaard):
        raise ValidationError("update_recipe_production vereist minimaal 1 veld")
    if provided.get("default_quantity") is not None and provided["default_quantity"] < 1:
        raise ValidationError("default_quantity moet >= 1 zijn")
    return non_none


def update_recipe_production(
    recipe: Recipe,
    default_quantity: int | None = None,
    production_loss: Decimal | None = None,
    bake_loss: Decimal | None = None,
    houd_voorraad: bool | None = None,
    uitgang: str | None = None,
    voorraad_eenheid: str | None = None,
    batch_invoer: bool | None = None,
    actor: Any = None,
    request: Any = None,
    producten_volgen: bool = True,
    verlies_standaard: tuple[bool, bool] = (False, False),
    batch_g: Decimal | None = None,
) -> Recipe:
    """Update alleen de productie- en voorraad-velden van een recept (sheet pad).

    Aantal, verlies, batch en per batch gaan via ``pas_toe`` (``ZetAantal``, ``ZetVerlies``,
    ``ZetBatch``, ``ZetPerBatch``; COMMIT_R6f) en ``schrijf_vorm``: een verlieswijziging laat de
    batch staan (G6), het stuk volgt uit de batch (V-batch). Het stuksgewicht is geen invoer meer
    (R16e); de schrijver blijft ``final_weight`` afleiden zolang het veld bestaat (terugdraaien). Alleen meegegeven velden (niet-None) tellen. Ingrediënten,
    koppels, bereiding en naam blijven ongewijzigd. Schrijft een ActivityLog-regel.

    *verlies_standaard*
    (productie, bak): het veld kwam leeg mee = volgt de standaard (R12a, alleen het ene
    opslagverzoek). *batch_g*: het batchgewicht (``ZetBatch``, G5: alles naar rato; R16d, de
    agent); een deeg dat niet eenduidig is weigert het.

    Voorraad (maak-artikel): de invariant verbruik+stuks wordt fail-closed geweigerd
    (``recipe.clean()``). Een weigering van een tak slaat niets op.
    """
    from recipes.services.calc.pas_toe.invoer import ProductieIn
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import productie_vorm
    from recipes.services.calc.schrijf import schrijf_vorm

    non_none = productievelden(
        recipe,
        {
            "default_quantity": default_quantity,
            "production_loss": production_loss,
            "bake_loss": bake_loss,
            "houd_voorraad": houd_voorraad,
            "uitgang": uitgang,
            "voorraad_eenheid": voorraad_eenheid,
            "batch_invoer": batch_invoer,
            "batch_g": batch_g,
        },
        verlies_standaard,
    )
    effectief_batch = batch_invoer if batch_invoer is not None else recipe.batch_invoer

    vorig = afleidstand(recipe)
    voorraad = {
        k: v for k, v in non_none.items() if k in ("houd_voorraad", "uitgang", "voorraad_eenheid")
    }
    with transaction.atomic():
        try:
            vorm, regels_mee = productie_vorm(
                recipe,
                ProductieIn(
                    default_quantity,
                    production_loss,
                    bake_loss,
                    batch_invoer,
                    *verlies_standaard,
                    batch_g,
                ),
            )
        except NietEenduidig:
            if batch_g is not None:
                raise ValidationError(
                    "Dit deeg is niet eenduidig; een batchgewicht kan pas als de rekenwijze vastligt."
                ) from None
            standaard = {
                veld: None
                for veld, aan in zip(
                    ("production_loss", "bake_loss"), verlies_standaard, strict=True
                )
                if aan
            }
            _productie_oude_weg(recipe, {**non_none, **standaard}, effectief_batch)
        else:
            for veld, waarde in voorraad.items():
                setattr(recipe, veld, waarde)
            # Fail-closed vangnet voor de verbruik+stuks-invariant, vóór er iets geschreven wordt.
            recipe.clean()
            if voorraad:
                recipe.save(update_fields=[*voorraad, "updated_at"])
            # Alleen de receptvelden, tenzij een gramdeeg meeschaalde: een productieopslag raakt
            # geen regel (G8, ook geen oude gram of invoerstand).
            schrijf_vorm(recipe, vorm, alleen_recept=not regels_mee)
        # Besluit 2a (PLAN_RECEPT_STUK_OF_BATCH): het productgewicht volgt een wijziging van het
        # afgeleide stuksgewicht. Niet bij het herstellen van een snapshot (``producten_volgen``).
        if producten_volgen:
            zet_productgewichten(recipe, vorig=vorig, actor=actor, request=request)

    log_activity(
        tenant=recipe.tenant,
        actor=actor,
        action="recipe_production_updated",
        target_type="recipe",
        target_id=recipe.id,
        target_label=recipe.name,
        changes={key: str(value) for key, value in non_none.items()},
        request=request,
    )

    return recipe
