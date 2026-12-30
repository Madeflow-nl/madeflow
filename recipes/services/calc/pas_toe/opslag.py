"""De structuuropslag van het receptscherm via ``pas_toe`` (COMMIT_R6e, ADR-0028).

``sla_structuur_op``: de invoer van het scherm (regels op naam, koppels op subrecept of inline
nieuw) wordt opgelost tot ids, vertaald met ``wijzigingen_uit_invoer``, door ``pas_toe`` gehaald
en met ``schrijf_vorm`` bewaard. Een regel in een deeg met meel bewaart daarna alleen zijn
percentage (P1). Volgorde, meel- en weekwatervlag, rol en hoofddeegvlag zijn geen getallen: die
neemt de vorm na ``pas_toe`` over uit de invoer.

# audit: geen gebruikersactie - onderdeel van update_recipe_structure, die zelf logt
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from recipes.constants import ComponentRole, IngredientCategory, Rekenwijze
from recipes.services.calc.pas_toe import nieuwe_sleutel, pas_toe_reeks, som
from recipes.services.calc.pas_toe.invoer import (
    KoppelIn,
    RegelIn,
    leeg,
    wijzigingen_uit_invoer,
)
from recipes.services.calc.pas_toe.lezen import (
    basisdeeg_info,
    batch_uit_motor,
    kind_info,
    vorm_van,
)
from recipes.services.calc.pas_toe.vorm import Geweigerd, KindInfo, KoppelVorm, RegelVorm, Vorm
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze
from recipes.services.calc.schrijf import schrijf_vorm
from recipes.services.ingredient_crud import get_or_create_ingredient

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe
    from recipes.services.recipe_create import ComponentInput, IngredientInput


class NietEenduidig(Exception):
    """Het deeg heeft geen rekenwijze en de invoer zegt ook niet welke (de motor raadt nog)."""


class NietDroog(Exception):
    """Deze invoer is niet in het geheugen toe te passen (R14d): er moet iets aangemaakt worden
    (een nieuw ingrediënt of een inline nieuw subrecept). Het voorbeeld neemt de oude weg."""


def _rekenwijze(
    recipe: Recipe, regels_in: list[tuple[bool, IngredientInput]], koppels_in: list[ComponentInput]
) -> str | None:
    """De rekenwijze voor de vorm: vastgelegd (``None`` = laat de vorm lezen wat er staat),
    afgeleid, of bij een leeg of gemengd deeg uit de invoer: meel met een getal = procentdeeg
    (een deeg met meel rekent in procenten, P1), nergens een percentage = gramdeeg.

    Raises:
        NietEenduidig: percentages zonder eigen meel (de oude schrijfweg, tot R7c).
    """
    if recipe.rekenwijze:
        return None
    uitkomst = afgeleide_rekenwijze(recipe)
    if uitkomst.eenduidig:
        return uitkomst.recept
    if any(meel and (i.percentage or i.amount_grams) for meel, i in regels_in):
        return Rekenwijze.PCT
    if any(i.percentage is not None for _, i in regels_in) or any(
        k.percentage is not None and k.role != ComponentRole.BASISDEEG for k in koppels_in
    ):
        if _nieuw(recipe) and _alles_in_gram(regels_in, koppels_in):
            # Een nieuw recept waarvan elke regel en koppel grammen heeft: een gramdeeg. Het
            # percentage zonder meel is een overblijfsel van het scherm (meelregel weggehaald of
            # overgetypt; onderzoek "niet eenduidig", de productowner 9 dec "1a").
            return Rekenwijze.GRAM
        raise NietEenduidig
    return Rekenwijze.GRAM


def _nieuw(recipe: Recipe) -> bool:
    """Een recept zonder rijen: net aangemaakt (geen erfenis van vóór de verbouwing, R7c)."""
    return not recipe.recipe_ingredients.exists() and not recipe.components.exists()


def _alles_in_gram(
    regels_in: list[tuple[bool, IngredientInput]], koppels_in: list[ComponentInput]
) -> bool:
    """Heeft elke regel en elk koppel (behalve een basisdeeg) een gewicht in gram?"""
    regels = [i for _, i in regels_in if i.percentage is not None or i.amount_grams is not None]
    koppels = [k for k in koppels_in if k.role != ComponentRole.BASISDEEG]
    return (
        bool(regels or koppels)
        and all(i.amount_grams is not None and i.amount_grams > 0 for i in regels)
        and all(k.amount_grams is not None and k.amount_grams > 0 for k in koppels)
    )


def _ingredient(tenant: Tenant, naam: str, droog: bool) -> Any:
    """Het ingrediënt op naam; *droog*: alleen zoeken (een nieuw ingrediënt is ``NietDroog``)."""
    from recipes.models import Ingredient

    if not droog:
        return get_or_create_ingredient(tenant, naam)[0]
    gevonden = Ingredient.objects.filter(tenant=tenant, name__iexact=naam.strip()).first()
    if gevonden is None:
        raise NietDroog(naam)
    return gevonden


def _regels_in(
    recipe: Recipe,
    tenant: Tenant,
    invoer: list[IngredientInput],
    droog: bool = False,
    basis: Any = None,
) -> list[tuple[RegelIn, int]]:
    """De invoer op ingrediënt-id. Een niet aangeraakte regel stuurt het scherm terug zoals hij
    opgeslagen is (ook een oude gram naast een percentage): zo'n gram is niet getypt. *basis*:
    de rijen van een open proef in het geheugen (R14e) in plaats van de tabellen."""
    from recipes.models import RecipeIngredient
    from recipes.services.calc.schrijf import zelfde_getal

    opgeslagen: dict[int, list[Decimal | None]] = {}
    for ing_id, gram in (
        [(r.ingredient_id, r.amount_grams) for r in basis.regels]
        if basis is not None
        else recipe.recipe_ingredients.order_by("display_order", "pk").values_list(
            "ingredient_id", "amount_grams"
        )
    ):
        opgeslagen.setdefault(ing_id, []).append(gram)
    uit: list[tuple[RegelIn, int]] = []
    for regel in invoer:
        ingredient = _ingredient(tenant, regel.ingredient_name, droog)
        is_flour = (
            regel.is_flour
            if regel.is_flour is not None
            else ingredient.category == IngredientCategory.BLOEM
        )
        vorige = opgeslagen.get(ingredient.pk) or [None]
        oud_gram = vorige.pop(0)
        stand = regel.input_mode
        if oud_gram is not None and zelfde_getal(
            RecipeIngredient, "amount_grams", oud_gram, regel.amount_grams
        ):
            stand = "pct"
        uit.append(
            (
                RegelIn(
                    ingredient.pk,
                    regel.percentage,
                    regel.amount_grams,
                    is_flour,
                    regel.is_weekwater,
                    stand,
                ),
                regel.display_order,
            )
        )
    return uit


def _kind(
    recipe: Recipe, tenant: Tenant, comp: ComponentInput, droog: bool = False
) -> Recipe | None:
    """Het subrecept van een koppel: bestaand (kring en bakkerij gecontroleerd) of inline nieuw
    (*droog*: ``NietDroog``)."""
    from recipes.models import Recipe as RecipeModel
    from recipes.services.recipe_create import (
        _assign_category_from_role,
        create_recipe,
        create_recipe_with_components,
        save_preparation_steps,
        validate_no_circular_ref,
    )

    if comp.child_recipe_id:
        validate_no_circular_ref(recipe.pk, comp.child_recipe_id, tenant)
        return RecipeModel.objects.get(pk=comp.child_recipe_id, tenant=tenant)
    nrd = comp.new_recipe_data
    if nrd is None:
        return None
    if droog:
        raise NietDroog(nrd.name)
    if RecipeModel.objects.filter(tenant=tenant, name__iexact=nrd.name).exists():
        raise ValidationError(f"Recipe with name '{nrd.name}' already exists")
    maak = create_recipe_with_components if nrd.components else create_recipe
    extra = {"components": nrd.components} if nrd.components else {}
    kind = maak(
        tenant=tenant,
        name=nrd.name,
        ingredients=nrd.ingredients,
        prep_time_hours=nrd.prep_time_hours,
        **extra,  # type: ignore[arg-type]
    )
    if nrd.preparation_steps:
        save_preparation_steps(kind, nrd.preparation_steps)
    _assign_category_from_role(kind, comp.role, tenant)
    return kind


def standaardbatch(vorm: Vorm) -> Decimal | None:
    """Een recept dat nog niets weegt maar wel een stuk heeft: aantal x stuk x verlies (G2)."""
    if not vorm.stuk or vorm.stuk <= 0:
        return None
    return som.gram(vorm.aantal * vorm.stuk * vorm.verliesfactor())


def _wordt_variant(vorm: Vorm, kind: Recipe, volgorde: int) -> Vorm:
    """Een nieuw basisdeeg zonder getal maakt van het recept een variant (gedrag van nu, tot de
    tak "koppel aan bestaand deeg" in R13a): het hele deeg van nu wordt het basisdeeg en blijft
    even zwaar; wat de invoer verder noemt, komt er als extra bij."""
    rest = KoppelVorm(
        sleutel=nieuwe_sleutel(vorm),
        kind_id=kind.pk,
        rol=ComponentRole.BASISDEEG,
        rekenwijze=Rekenwijze.REST,
        getal=None,
        volgorde=volgorde,
    )
    return replace(
        vorm,
        rekenwijze=Rekenwijze.PCT,
        regels=(),
        koppels=(rest,),
        basisdeeg=basisdeeg_info(kind),
        per_batch=False,
        kinderen=(),
    )


def _lege_erbij(
    vorm: Vorm,
    regels: list[tuple[RegelIn, int]],
    koppels: list[tuple[KoppelIn, ComponentInput]],
) -> Vorm:
    """Nieuwe regels en koppels zonder getal: erbij zonder getal, zoals nu (de motor rekent ze
    met zijn vangnet tot R7c; ``_weiger_nieuwe_koppeling_zonder_hoeveelheid`` bewaakt het
    scherm)."""
    aantal: dict[int, int] = {}
    for r in vorm.regels:
        aantal[r.ingredient_id] = aantal.get(r.ingredient_id, 0) + 1
    extra_regels: list[RegelVorm] = []
    for regel, volgorde in regels:
        if aantal.get(regel.ingredient_id, 0) > 0:
            aantal[regel.ingredient_id] -= 1
            continue
        if leeg(regel.percentage, regel.amount_grams):
            extra_regels.append(
                RegelVorm(
                    sleutel=nieuwe_sleutel(vorm),
                    ingredient_id=regel.ingredient_id,
                    getal=None,
                    is_flour=regel.is_flour,
                    is_weekwater=regel.is_weekwater,
                    volgorde=volgorde,
                )
            )
    gekoppeld = {k.kind_id for k in vorm.koppels}
    extra_koppels = tuple(
        KoppelVorm(
            sleutel=nieuwe_sleutel(vorm),
            kind_id=k.kind_id,
            rol=k.rol,
            rekenwijze=Rekenwijze.ONBEPAALD,
            getal=None,
        )
        for k, _ in koppels
        if k.kind_id not in gekoppeld and leeg(k.percentage, k.amount_grams)
    )
    if not extra_regels and not extra_koppels:
        return vorm
    return replace(
        vorm,
        regels=(*vorm.regels, *extra_regels),
        koppels=(*vorm.koppels, *extra_koppels),
    )


def _vlaggen(
    vorm: Vorm,
    regels: list[tuple[RegelIn, int]],
    koppels: list[tuple[KoppelIn, ComponentInput]],
    vorige_vlaggen: dict[int, bool],
) -> Vorm:
    """Volgorde, meel- en weekwatervlag, rol en hoofddeegvlag uit de invoer (geen getallen)."""
    vrij: dict[int, list[tuple[RegelIn, int]]] = {}
    for regel, volgorde in regels:
        vrij.setdefault(regel.ingredient_id, []).append((regel, volgorde))
    nieuwe_regels = []
    for r in vorm.regels:
        regel, volgorde = vrij[r.ingredient_id].pop(0)
        nieuwe_regels.append(
            replace(r, is_flour=regel.is_flour, is_weekwater=regel.is_weekwater, volgorde=volgorde)
        )
    per_kind = {k.kind_id: comp for k, comp in koppels}
    nieuwe_koppels = []
    for k in vorm.koppels:
        comp = per_kind[k.kind_id]
        vlag = vorige_vlaggen.get(k.kind_id, False)
        hoofd = vlag if comp.is_main_dough_ingredient is None else comp.is_main_dough_ingredient
        nieuwe_koppels.append(
            replace(
                k,
                rol=comp.role,
                hoofd=bool(hoofd) and comp.role != ComponentRole.BASISDEEG,
                volgorde=comp.display_order,
            )
        )
    return replace(vorm, regels=tuple(nieuwe_regels), koppels=tuple(nieuwe_koppels))


def sla_structuur_op(
    recipe: Recipe,
    tenant: Tenant,
    ingredient_inputs: list[IngredientInput],
    component_inputs: list[ComponentInput],
    vorige_vlaggen: dict[int, bool],
    *,
    alles_afleiden: bool = False,
) -> Vorm:
    """Bewaar de regels en koppels van de invoer via ``pas_toe``; geeft de bewaarde vorm.

    ``alles_afleiden`` (herstelcommando): ook zonder wijziging een vast gewicht omzetten naar een
    percentage (K1).

    Raises:
        NietEenduidig: het deeg is niet eenduidig (de aanroeper neemt de oude schrijfweg).
        ValidationError: een tak weigert (de melding van de tak), of iets hoort bij een andere
            bakkerij of maakt een kring; niets wordt bewaard (de aanroeper houdt de transactie).
    """
    vorm, behoud = structuur_vorm(
        recipe,
        tenant,
        ingredient_inputs,
        component_inputs,
        vorige_vlaggen,
        alles_afleiden=alles_afleiden,
    )
    schrijf_vorm(recipe, vorm, behoud_oude_grammen=behoud)
    return vorm


def structuur_vorm(
    recipe: Recipe,
    tenant: Tenant,
    ingredient_inputs: list[IngredientInput],
    component_inputs: list[ComponentInput],
    vorige_vlaggen: dict[int, bool],
    *,
    alles_afleiden: bool = False,
    droog: bool = False,
    basis: Any = None,
) -> tuple[Vorm, bool]:
    """De vorm na de invoer (nog niet geschreven), en of ``schrijf_vorm`` oude grammen naast een
    percentage moet laten staan (G8: geen getal veranderd). *droog* (het voorbeeld, R14d): niets
    aanmaken; een nieuw ingrediënt of inline subrecept is ``NietDroog``. *basis* (R14e): de vorm
    en rijen van een open proef in het geheugen (``voorbeeld_geheugen.Basis``), niet de tabellen.

    Raises:
        NietEenduidig, NietDroog, ValidationError: zoals ``sla_structuur_op``.
    """
    regels = _regels_in(recipe, tenant, ingredient_inputs, droog, basis)
    rekenwijze = _rekenwijze(
        recipe,
        [(r.is_flour, i) for (r, _), i in zip(regels, ingredient_inputs, strict=True)],
        component_inputs,
    )
    koppels: list[tuple[KoppelIn, ComponentInput]] = []
    kinderen: dict[int, KindInfo] = {}
    nieuw_basisdeeg: tuple[Recipe, int] | None = None
    for comp in component_inputs:
        kind = _kind(recipe, tenant, comp, droog)
        if kind is None:
            continue
        koppels.append((KoppelIn(kind.pk, comp.role, comp.percentage, comp.amount_grams), comp))
        kinderen[kind.pk] = kind_info(kind)
        if comp.role == ComponentRole.BASISDEEG and leeg(comp.percentage, comp.amount_grams):
            nieuw_basisdeeg = (kind, comp.display_order)
    vorm = basis.stand.vorm if basis is not None else vorm_van(recipe, rekenwijze=rekenwijze)
    if vorm.batch_g is None:
        vorm = replace(vorm, batch_g=batch_uit_motor(recipe) or standaardbatch(vorm))
    if nieuw_basisdeeg is not None and vorm.basisdeeg is None:
        vorm = _wordt_variant(vorm, *nieuw_basisdeeg)
    gelezen = vorm
    if alles_afleiden:
        vorm = som.normaliseer(vorm)
    wijzigingen = wijzigingen_uit_invoer(
        vorm, [r for r, _ in regels], [k for k, _ in koppels], kinderen
    )
    if isinstance(wijzigingen, Geweigerd):
        raise ValidationError(wijzigingen.melding)
    uitkomst = pas_toe_reeks(vorm, wijzigingen)
    if isinstance(uitkomst, Geweigerd):
        raise ValidationError(uitkomst.melding)
    vorm = uitkomst
    # G8: verandert er geen getal, dan blijven oude grammen naast een percentage staan (P1 maakt
    # ze pas bij een echte wijziging leeg); alleen vlaggen en volgorde worden geschreven.
    behoud = not wijzigingen and vorm == gelezen
    vorm = _lege_erbij(vorm, regels, koppels)
    return _vlaggen(vorm, regels, koppels, vorige_vlaggen), behoud
