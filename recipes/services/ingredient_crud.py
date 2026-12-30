"""Ingredient CRUD service.

Business logic for creating, updating, and archiving ingredients.
Extracted from ingredient_api.py views per Fase 2 plan.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _

from core.allergen_service import suggest_allergens_for_name
from recipes.constants import IngredientCategory, guess_category
from recipes.models import Ingredient, IngredientChangeLog, RecipeIngredient
from recipes.services.ingredient_voorstel import melding_zeker_ontbreekt, zekere_aanvulling

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant

NUTRITION_FIELDS = (
    "energy_kj",
    "fat",
    "saturated_fat",
    "carbohydrates",
    "sugars",
    "protein",
    "salt",
)


def _auto_allergenen(
    name: str, allergens: list[str] | None, *, auto: bool
) -> tuple[list[str], list[str]]:
    """De allergenen bij aanmaken en welke daarvan uit de naam geraden zijn.

    Alleen zonder meegegeven allergenen en met *auto*: de suggestie uit de naam plus de zekere
    allergenen die de gedeelde lijst niet kent (notenmix -> noten), ook bij een pakbon of recept
    dat het ingrediënt aanmaakt (koude blik d89dfcc32, M1).
    """
    zeker = zekere_aanvulling(name)
    if allergens or not auto:
        # Ook met zelf gekozen allergenen gaat een zeker allergeen niet verloren (Notenmix met
        # alleen Pinda bewaarde geen Noten; koude blik 9453906d4, middel 5).
        eigen = list(allergens or [])
        erbij = [c for c in zeker if c not in eigen]
        return eigen + erbij, erbij
    geraden = [s["code"] for s in suggest_allergens_for_name(name)]
    geraden += [c for c in zeker if c not in geraden]
    return geraden, geraden[:]


def create_ingredient(
    tenant: Tenant,
    name: str,
    *,
    category: str | None = None,
    allergens: list[str] | None = None,
    cost_per_kg: Decimal | None = None,
    nutrition: dict[str, Decimal] | None = None,
    is_organic: bool = False,
    gewicht_per_stuk_g: Decimal | None = None,
    allergen_free: bool = False,
    allergens_confirmed: bool | None = None,
    category_chosen: bool = False,
    auto_allergens_enabled: bool = True,
    auto_nutrition_enabled: bool = True,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> tuple[Ingredient, dict[str, Any]]:
    """Create a new ingredient with auto-fill for allergens and nutrition.

    ``allergens_confirmed`` / ``allergen_free``: de bakker bevestigde de allergenen (of koos
    "bevat geen allergenen"); anders krijgt het ingredient ``allergenen_onbevestigd`` en komt het op
    Aandacht nodig. ``allergens_confirmed`` False is "nog niet bevestigd" (de modal met open
    vragen, "Toevoegen, allergenen nog open"): dan telt ook "bevat geen allergenen" niet als
    bevestiging (koude blik 8 dec 2026, punt 3). None = niet gezegd. ``category_chosen``: de bakker koos de soort zelf, dus ook "overig" blijft staan.
    ``auto_*_enabled=False``: de bakker koos bewust anders of "later"; er wordt niets bijgegokt.

    Returns (ingredient, extras) where extras contains auto_allergens
    and auto_nutrition flags for the response.

    If an ingredient with the same name already exists (case-insensitive),
    returns the existing one with extras={'existing': True}.
    """
    existing = Ingredient.objects.filter(tenant=tenant, name__iexact=name).first()
    if existing:
        return existing, {"existing": True, "auto_allergens": [], "auto_nutrition": False}

    # Een gekozen categorie wint van de naam. "Overig" is de stand waarin het formulier
    # opent en telt daarom niet als keuze: dan raadt de naam (Emmerbloem blijft bloem).
    if category not in dict(IngredientCategory.CHOICES) or (
        category == IngredientCategory.OVERIG and not category_chosen
    ):
        category = guess_category(name)

    # Auto-fill allergens from name when none explicitly provided
    # Miste de bakker een zeker allergeen, dan blijft het ingrediënt onbevestigd: wat erbij kwam,
    # heeft hij niet gezien ("bevat geen allergenen" bij een notenmix bevestigt niets).
    zeker_compleet = not (
        _ontbrekend_zeker(name, allergens) if (allergens or allergen_free) else False
    )
    allergens, auto_allergens = _auto_allergenen(
        name, allergens, auto=auto_allergens_enabled and not allergen_free
    )
    # Een allergeen erbij en tegelijk "bevat geen allergenen" kan niet.
    allergen_free = allergen_free and not allergens

    # Auto-fill nutrition from NEVO data when not explicitly provided
    from recipes.nutrition_data import suggest_nutrition_for_name

    nutrition_kwargs: dict[str, Decimal] = {}
    auto_nutrition = False
    if nutrition:
        nutrition_kwargs = nutrition
    elif auto_nutrition_enabled:
        suggested = suggest_nutrition_for_name(name)
        if suggested:
            nutrition_kwargs = dict(suggested)
            auto_nutrition = True

    try:
        # Savepoint: raakt de INSERT de unique-constraint (tenant, name), dan blijft de
        # omliggende transactie bruikbaar. Zonder dit sleept een gelijktijdige aanmaak de
        # hele recept-save mee de fout in.
        with transaction.atomic():
            ingredient = Ingredient.objects.create(
                tenant=tenant,
                name=name,
                category=category,
                allergens=allergens,
                allergen_free=allergen_free,
                allergenen_onbevestigd=not (
                    zeker_compleet
                    and (
                        allergens_confirmed or (allergen_free and allergens_confirmed is not False)
                    )
                ),
                cost_per_kg=cost_per_kg,
                is_organic=is_organic,
                gewicht_per_stuk_g=gewicht_per_stuk_g,
                **nutrition_kwargs,
            )
    except IntegrityError:
        # Race: een gelijktijdig verzoek (dubbelklik op import-bevestigen) maakte hetzelfde
        # ingredient net aan. Hergebruiken is hier het juiste antwoord, precies zoals de
        # get_or_create die dit pad eerder gebruikte.
        raced = Ingredient.objects.filter(tenant=tenant, name__iexact=name).first()
        if raced is None:
            raise
        return raced, {"existing": True, "auto_allergens": [], "auto_nutrition": False}

    # De beginprijs hoort in het spoor: zonder spoor wijkt hij nooit voor een latere levering.
    beginprijs = {"cost_per_kg": {"old": None, "new": str(cost_per_kg)}} if cost_per_kg else {}
    _log_change(ingredient, user, "created", beginprijs)

    return ingredient, {
        "existing": False,
        "auto_allergens": auto_allergens,
        "auto_nutrition": auto_nutrition,
    }


def get_or_create_ingredient(
    tenant: Tenant,
    name: str,
    *,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> tuple[Ingredient, bool]:
    """Zoek een ingredient op naam binnen de tenant, of maak het aan met auto-fill.

    Waarheids-contract:
    - Een bestaand ingredient (hoofdletter-ongevoelig, ``name__iexact``) wordt teruggegeven
      en NOOIT gewijzigd; handmatig ingevulde voeding of allergenen blijven staan.
    - Een nieuw ingredient krijgt categorie, allergeen-suggestie en NEVO-voeding via
      ``create_ingredient``, zodat elk recept-pad hetzelfde resultaat geeft als de kennisbank.
    - Fail-safe: geen NEVO- of allergeen-match betekent lege velden, nooit een fout.

    Retourneert ``(ingredient, created)``.
    """
    ingredient, extras = create_ingredient(tenant, name.strip(), user=user)
    return ingredient, not extras["existing"]


_UNSET: Any = object()


def _ontbrekend_zeker(naam: str, allergens: list[str] | None) -> list[str]:
    """De zekere allergenen uit *naam* (``zekere_aanvulling``) die niet in *allergens* staan."""
    return [c for c in zekere_aanvulling(naam) if c not in (allergens or [])]


def _weiger_zonder_zeker(ingredient: Ingredient) -> None:
    """Bevestigen zonder een allergeen dat zeker in de naam zit, wordt geweigerd (notenmix)."""
    ontbreekt = _ontbrekend_zeker(ingredient.name, ingredient.allergens)
    if ontbreekt:
        raise ValueError(melding_zeker_ontbreekt(ingredient.name, ontbreekt))


def mark_ingredients_allergen_free(
    tenant: Tenant,
    ingredient_ids: list[int],
    *,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> int:
    """Markeer tenant-ingredienten als 'gecontroleerd allergeen-vrij' (allergen_free=True).

    **Fail-safe**: alleen ingredienten ZONDER allergenen worden gemarkeerd; een ingredient dat
    al allergenen draagt vrij-markeren zou tegenstrijdig zijn (en gevaarlijk), dus dat slaan we
    over. Tenant-gescopt. Hergebruikt `update_ingredient` per regel zodat elke wijziging in de
    activity-log landt. Retourneert het aantal daadwerkelijk gemarkeerde ingredienten."""
    marked = 0
    ingredients = Ingredient.objects.filter(tenant=tenant, pk__in=ingredient_ids, is_active=True)
    for ingredient in ingredients:
        if ingredient.allergens or ingredient.allergen_free:
            continue
        if _ontbrekend_zeker(ingredient.name, ingredient.allergens):
            continue  # een notenmix is nooit allergeenvrij
        update_ingredient(ingredient, tenant, allergen_free=True, user=user)
        marked += 1
    return marked


def _allergenen_gewijzigd(
    ingredient: Ingredient, allergens: list[str] | None, allergen_free: bool | None
) -> bool:
    """Wijzigt deze opslag de allergeenstand echt (niet: dezelfde lijst opnieuw meegestuurd)?"""
    if allergens is not None and sorted(allergens) != sorted(ingredient.allergens or []):
        return True
    return allergen_free is not None and bool(allergen_free) != bool(ingredient.allergen_free)


def _bevestig_allergenen(
    ingredient: Ingredient,
    gewijzigd: bool,
    allergens_bevestigd: bool | None,
) -> bool:
    """Zet ``allergenen_onbevestigd`` uit als de bakker de allergenen bevestigt; True als gezet.

    Bevestigen kan expliciet (knop "Allergenen kloppen") of door de allergenen of "bevat geen
    allergenen" echt te wijzigen (*gewijzigd*). Dezelfde lijst opnieuw meesturen (QuickView en de
    modal doen dat bij elke opslag) bevestigt niets: anders ging de vlag uit bij alleen een prijs
    (koude blik ecee1cee7, M1). Een bevestiging zonder allergenen en zonder "bevat geen
    allergenen" is een leeg bevestigen en wordt geweigerd. *allergens_bevestigd* False (de modal
    met open vragen) bevestigt nooit, ook niet door een wijziging (koude blik 8 dec 2026, punt 3).
    """
    if allergens_bevestigd is False:
        return False
    heeft_stand = bool(ingredient.allergens) or ingredient.allergen_free
    if allergens_bevestigd and not heeft_stand:
        raise ValueError(_("Kies allergenen of vink 'bevat geen allergenen' aan om te bevestigen"))
    if heeft_stand and (allergens_bevestigd or gewijzigd):
        ingredient.allergenen_onbevestigd = False
        return True
    return False


def _controleer_allergenen(
    ingredient: Ingredient, gewijzigd: bool, allergens_bevestigd: bool | None, hernoemd: bool
) -> bool:
    """Weigert een zeker allergeen weghalen; True als de allergenen nu bevestigd zijn.

    Een zeker allergeen (notenmix -> noten) gaat er langs geen enkele weg af: ook niet via
    Bewerken in de QuickView of een nieuwe naam (bakkersproef 9 dec 2026, R1). Dezelfde lijst
    opnieuw meesturen (een prijs wijzigen bij een oud record) blijft kunnen.
    """
    if gewijzigd or hernoemd:
        _weiger_zonder_zeker(ingredient)
    if _bevestig_allergenen(ingredient, gewijzigd, allergens_bevestigd):
        _weiger_zonder_zeker(ingredient)
        return True
    return False


def _controleer_unieke_naam(ingredient: Ingredient, tenant: Tenant, name: str) -> None:
    """Naam-uniciteit is een bedrijfsregel (vergt de DB): vangnet per ADR-0002."""
    if (
        Ingredient.objects.filter(tenant=tenant, name__iexact=name)
        .exclude(pk=ingredient.pk)
        .exists()
    ):
        raise ValueError(_("Er bestaat al een ingredient met deze naam"))


def update_ingredient(
    ingredient: Ingredient,
    tenant: Tenant,
    *,
    name: str | None = None,
    category: str | None = None,
    unit: str | None = None,
    allergens: list[str] | None = None,
    cost_per_kg: Decimal | None = _UNSET,
    allergen_free: bool | None = None,
    allergens_bevestigd: bool | None = None,
    nutrition: dict[str, Decimal | None] | None = None,
    herkomst: dict[str, Any] | None = None,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> dict[str, Any]:
    """Update ingredient fields and log changes.

    All field parameters default to "don't update". For nullable model fields
    (cost_per_kg), a sentinel distinguishes "not provided" from "set to null".
    ``herkomst`` (bv. de levering waar een prijs uit komt) gaat mee in de changelog, ook als
    de waarde gelijk bleef: zo blijft bekend van welke datum de prijs is.
    Returns dict of changes for the response.
    """
    old_values: dict[str, Any] = {
        "name": ingredient.name,
        "category": ingredient.category,
        "allergens": ingredient.allergens,
        "cost_per_kg": str(ingredient.cost_per_kg) if ingredient.cost_per_kg is not None else None,
        "allergen_free": ingredient.allergen_free,
        "allergenen_onbevestigd": ingredient.allergenen_onbevestigd,
    }
    old_nutrition = {
        f: str(getattr(ingredient, f)) if getattr(ingredient, f) is not None else None
        for f in NUTRITION_FIELDS
    }

    update_fields = ["updated_at"]

    if name is not None:
        _controleer_unieke_naam(ingredient, tenant, name)
        ingredient.name = name
        update_fields.append("name")

    if category is not None:
        ingredient.category = category
        update_fields.append("category")

    if unit is not None:
        ingredient.unit = unit
        update_fields.append("unit")

    allergenen_gewijzigd = _allergenen_gewijzigd(ingredient, allergens, allergen_free)

    if allergens is not None:
        ingredient.allergens = allergens
        update_fields.append("allergens")

    if cost_per_kg is not _UNSET:
        ingredient.cost_per_kg = cost_per_kg
        update_fields.append("cost_per_kg")

    if allergen_free is not None:
        ingredient.allergen_free = allergen_free
        update_fields.append("allergen_free")

    if _controleer_allergenen(
        ingredient,
        allergenen_gewijzigd,
        allergens_bevestigd,
        name not in (None, old_values["name"]),
    ):
        update_fields.append("allergenen_onbevestigd")

    if nutrition is not None:
        for field, value in nutrition.items():
            if field in NUTRITION_FIELDS:
                setattr(ingredient, field, value)
                update_fields.append(field)

    ingredient.save(update_fields=update_fields)

    # Build delta and log
    new_values: dict[str, Any] = {
        "name": ingredient.name,
        "category": ingredient.category,
        "allergens": ingredient.allergens,
        "cost_per_kg": str(ingredient.cost_per_kg) if ingredient.cost_per_kg is not None else None,
        "allergen_free": ingredient.allergen_free,
        "allergenen_onbevestigd": ingredient.allergenen_onbevestigd,
    }
    changes: dict[str, Any] = {
        k: {"old": old_values[k], "new": new_values[k]}
        for k in old_values
        if old_values[k] != new_values[k]
    }
    new_nutrition = {
        f: str(getattr(ingredient, f)) if getattr(ingredient, f) is not None else None
        for f in NUTRITION_FIELDS
    }
    if old_nutrition != new_nutrition:
        changes["nutrition"] = {"old": old_nutrition, "new": new_nutrition}

    _log_change(ingredient, user, "updated", changes, herkomst=herkomst)
    _allergenen_naar_producten(ingredient, user, changes)
    return changes


def _allergenen_naar_producten(ingredient: Ingredient, user: Any, changes: dict[str, Any]) -> None:
    """Een allergeen erbij op een ingrediënt staat meteen op etiket en webshop van elk product
    dat het (ook via een subrecept) gebruikt (besluit productowner 10 dec 2026, "1a")."""
    from recipes.models import Recipe
    from recipes.services.sync_products import allergenen_bijwerken

    if "allergens" not in changes:
        return
    for recipe in Recipe.objects.filter(
        tenant_id=ingredient.tenant_id, recipe_ingredients__ingredient=ingredient
    ).distinct():
        allergenen_bijwerken(recipe, actor=user)


def archive_ingredient(
    ingredient: Ingredient,
    *,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> int:
    """Archive an ingredient. Returns active recipe usage count."""
    active_recipe_count = (
        RecipeIngredient.objects.filter(
            ingredient=ingredient,
            recipe__is_active=True,
            recipe__tenant=ingredient.tenant,
        )
        .values("recipe_id")
        .distinct()
        .count()
    )

    ingredient.is_active = False
    ingredient.save(update_fields=["is_active", "updated_at"])
    _log_change(ingredient, user, "archived", {})

    return active_recipe_count


def recepten_met_ingredient(tenant: Tenant, ingredient: Ingredient) -> int:
    """In hoeveel actieve recepten van *tenant* het ingrediënt staat (R13b, meelvinkje).

    Het meelvinkje hoort bij de regel: een andere categorie verandert bestaande recepten niet.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.models import Recipe

    return (
        Recipe.objects.filter(
            tenant=tenant, is_active=True, recipe_ingredients__ingredient=ingredient
        )
        .distinct()
        .count()
    )


def get_ingredient_categories(tenant: Tenant, ingredient_ids: list[int]) -> dict[int, str]:
    """Fetch ingredient -> category mapping. Used by production app."""
    return dict(
        Ingredient.objects.filter(pk__in=ingredient_ids, tenant=tenant).values_list(
            "pk", "category"
        )
    )


def _log_change(
    ingredient: Ingredient,
    user: AbstractBaseUser | AnonymousUser | None,
    action: str,
    changes: dict[str, Any],
    *,
    herkomst: dict[str, Any] | None = None,
) -> None:
    """Create an IngredientChangeLog entry if applicable."""
    if herkomst:
        changes = {**changes, "herkomst": herkomst}
    if not changes and action not in ("created", "archived", "restored"):
        return
    resolved_user = (
        user if user and hasattr(user, "is_authenticated") and user.is_authenticated else None
    )
    IngredientChangeLog.objects.create(
        ingredient=ingredient,
        user=resolved_user,  # type: ignore[misc]
        action=action,
        changes=changes,
    )
