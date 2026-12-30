"""Eén schrijver voor de regels en koppels van een recept (ADR-0027).

`schrijf_regels` en `schrijf_koppels` krijgen de gewenste vorm en schrijven alleen het verschil
met de bestaande rijen weg: bijwerken, toevoegen, verwijderen. Is er geen verschil, dan gebeurt
er niets en houden de rijen hun primaire sleutel. Dit vervangt weggooien en opnieuw aanmaken.

De functies bepalen niets over de inhoud: wat een schrijver aanlevert (percentages, grammen,
vlaggen) komt er precies zo in als bij een verse `create`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import models
from django.db.backends.utils import format_number

from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient

if TYPE_CHECKING:
    from recipes.services.calc.pas_toe.vorm import Vorm

REGEL_VELDEN = (
    "percentage",
    "amount_grams",
    "input_mode",
    "is_flour",
    "is_weekwater",
    "display_order",
)
KOPPEL_VELDEN = (
    "role",
    "is_main_dough_ingredient",
    "amount_grams",
    "percentage",
    "display_order",
)


@dataclass(frozen=True)
class GewensteRegel:
    """Eén ingrediëntregel zoals hij in de database moet staan."""

    ingredient_id: int
    percentage: Decimal | None
    amount_grams: Decimal | None
    input_mode: str
    is_flour: bool
    is_weekwater: bool = False
    display_order: int = 0


@dataclass(frozen=True)
class GewenstKoppel:
    """Eén koppeling met een subrecept zoals hij in de database moet staan."""

    child_recipe_id: int
    role: str
    is_main_dough_ingredient: bool = False
    amount_grams: Decimal | None = None
    percentage: Decimal | None = None
    display_order: int = 0


@dataclass(frozen=True)
class Verschil:
    """Wat een schrijfactie deed, in aantallen rijen."""

    bijgewerkt: int = 0
    toegevoegd: int = 0
    verwijderd: int = 0

    @property
    def iets(self) -> bool:
        return bool(self.bijgewerkt or self.toegevoegd or self.verwijderd)


def _zoals_opgeslagen(model: type[models.Model], veld: str, waarde: Any) -> Any:
    """De waarde zoals de database hem bewaart, zodat 100 en 100.0000 gelijk tellen.

    Een decimaal wordt met dezelfde functie afgerond als bij het wegschrijven; zo wordt een
    waarde met meer decimalen dan de kolom niet bij elke opslag als "gewijzigd" gezien.
    """
    field = model._meta.get_field(veld)
    if isinstance(field, models.DecimalField) and waarde is not None:
        return format_number(Decimal(str(waarde)), field.max_digits, field.decimal_places)
    return waarde


def _gewijzigde_velden(rij: models.Model, gewenst: Any, velden: tuple[str, ...]) -> list[str]:
    model = type(rij)
    return [
        veld
        for veld in velden
        if _zoals_opgeslagen(model, veld, getattr(rij, veld))
        != _zoals_opgeslagen(model, veld, getattr(gewenst, veld))
    ]


def zelfde_getal(model: type[models.Model], veld: str, links: Any, rechts: Any) -> bool:
    """Zijn twee waarden na opslaan hetzelfde getal (100 en 100.0000, 65 en 65.00000001)?"""
    return bool(_zoals_opgeslagen(model, veld, links) == _zoals_opgeslagen(model, veld, rechts))


def behoud_invoerstand(recipe: Recipe, gewenst: list[GewensteRegel]) -> list[GewensteRegel]:
    """Een regel waarvan percentage en gewicht niet veranderen, houdt zijn `input_mode`.

    `input_mode` per regel is "zo heeft de bakker het getypt" (ADR-0027). Het scherm stuurt
    hem bij elke opslag opnieuw af uit de stand van het scherm; zonder dit klapte hij om bij
    een regel die niemand aanraakte.
    """
    vrij: dict[int, list[RecipeIngredient]] = {}
    for rij in RecipeIngredient.objects.filter(recipe=recipe).order_by("display_order", "pk"):
        vrij.setdefault(rij.ingredient_id, []).append(rij)
    uit: list[GewensteRegel] = []
    for regel in gewenst:
        kandidaten = vrij.get(regel.ingredient_id)
        oud = kandidaten.pop(0) if kandidaten else None
        if (
            oud is not None
            and oud.input_mode != regel.input_mode
            and zelfde_getal(RecipeIngredient, "percentage", oud.percentage, regel.percentage)
            and zelfde_getal(RecipeIngredient, "amount_grams", oud.amount_grams, regel.amount_grams)
        ):
            regel = replace(regel, input_mode=oud.input_mode)
        uit.append(regel)
    return uit


def _met_oude_gram(rij: Any, gewenst: Any, model: type[models.Model]) -> Any:
    """Een percentage dat niet verandert, houdt zijn oude gram (G8, ``behoud_oude_grammen``)."""
    if (
        gewenst.amount_grams is None
        and gewenst.percentage is not None
        and zelfde_getal(model, "percentage", rij.percentage, gewenst.percentage)
    ):
        return replace(gewenst, amount_grams=rij.amount_grams)
    return gewenst


def schrijf_regels(
    recipe: Recipe, gewenst: list[GewensteRegel], *, behoud_oude_grammen: bool = False
) -> Verschil:
    """Breng de ingrediëntregels van *recipe* in de gewenste vorm; schrijf alleen het verschil.

    Een bestaande rij hoort bij een gewenste regel met hetzelfde ingrediënt; komt een ingrediënt
    vaker voor (water in twee delen), dan in volgorde van voorkomen. Zo houdt een dubbel
    ingrediënt twee stabiele rijen.
    """
    ingredient_ids = {g.ingredient_id for g in gewenst}
    eigen = set(
        Ingredient.objects.filter(pk__in=ingredient_ids, tenant_id=recipe.tenant_id).values_list(
            "pk", flat=True
        )
    )
    if ingredient_ids - eigen:
        raise ValidationError("Ingrediënt hoort niet bij deze bakkerij.")

    vrij: dict[int, list[RecipeIngredient]] = {}
    for rij in RecipeIngredient.objects.filter(recipe=recipe).order_by("display_order", "pk"):
        vrij.setdefault(rij.ingredient_id, []).append(rij)

    bijgewerkt = toegevoegd = 0
    for regel in gewenst:
        kandidaten = vrij.get(regel.ingredient_id)
        if kandidaten:
            rij = kandidaten.pop(0)
            if behoud_oude_grammen:
                regel = _met_oude_gram(rij, regel, RecipeIngredient)
            velden = _gewijzigde_velden(rij, regel, REGEL_VELDEN)
            if velden:
                for veld in velden:
                    setattr(rij, veld, getattr(regel, veld))
                rij.save(update_fields=velden)
                bijgewerkt += 1
        else:
            RecipeIngredient.objects.create(
                recipe=recipe,
                ingredient_id=regel.ingredient_id,
                **{veld: getattr(regel, veld) for veld in REGEL_VELDEN},
            )
            toegevoegd += 1

    over = [rij.pk for rijen in vrij.values() for rij in rijen]
    if over:
        RecipeIngredient.objects.filter(pk__in=over).delete()
    return Verschil(bijgewerkt=bijgewerkt, toegevoegd=toegevoegd, verwijderd=len(over))


def schrijf_koppels(
    recipe: Recipe, gewenst: list[GewenstKoppel], *, behoud_oude_grammen: bool = False
) -> Verschil:
    """Breng de koppelingen van *recipe* in de gewenste vorm; schrijf alleen het verschil.

    Een recept koppelt een subrecept hooguit één keer (databaseregel), dus het subrecept is de
    sleutel. De aanroeper bewaakt kringverwijzingen; hier alleen de bakkerij en dubbelen.
    """
    kind_ids = [g.child_recipe_id for g in gewenst]
    if len(set(kind_ids)) != len(kind_ids):
        raise ValidationError("Een subrecept kan maar één keer gekoppeld zijn.")
    eigen = set(
        Recipe.objects.filter(pk__in=kind_ids, tenant_id=recipe.tenant_id).values_list(
            "pk", flat=True
        )
    )
    if set(kind_ids) - eigen:
        raise ValidationError("Subrecept hoort niet bij deze bakkerij.")
    if recipe.pk in kind_ids:
        raise ValidationError("Een recept kan zichzelf niet als subrecept hebben.")

    bestaand = {
        rij.child_recipe_id: rij for rij in RecipeComposition.objects.filter(parent_recipe=recipe)
    }
    over = [rij.pk for kind_id, rij in bestaand.items() if kind_id not in set(kind_ids)]
    # Eerst verwijderen: een nieuwe koppeling mag de plek van een oude innemen.
    if over:
        RecipeComposition.objects.filter(pk__in=over).delete()

    bijgewerkt = toegevoegd = 0
    for koppel in gewenst:
        rij = bestaand.get(koppel.child_recipe_id)
        if rij is not None:
            if behoud_oude_grammen:
                koppel = _met_oude_gram(rij, koppel, RecipeComposition)
            velden = _gewijzigde_velden(rij, koppel, KOPPEL_VELDEN)
            if velden:
                for veld in velden:
                    setattr(rij, veld, getattr(koppel, veld))
                if rij.rekenwijze:
                    # De vastgelegde rekenwijze hoort bij de oude velden (databaseregel); de
                    # aanroeper legt hem na het schrijven opnieuw vast (`leg_rekenwijze_vast`).
                    rij.rekenwijze = ""
                    velden = [*velden, "rekenwijze"]
                rij.save(update_fields=velden)
                bijgewerkt += 1
        else:
            RecipeComposition.objects.create(
                parent_recipe=recipe,
                child_recipe_id=koppel.child_recipe_id,
                **{veld: getattr(koppel, veld) for veld in KOPPEL_VELDEN},
            )
            toegevoegd += 1
    return Verschil(bijgewerkt=bijgewerkt, toegevoegd=toegevoegd, verwijderd=len(over))


RECEPT_VELDEN = (
    "rekenwijze",
    "batch_g",
    "final_weight",
    "default_quantity",
    "production_loss",
    "bake_loss",
    "batch_invoer",
)


def gewenst_uit_vorm(vorm: Vorm) -> tuple[list[GewensteRegel], list[GewenstKoppel]]:
    from recipes.constants import Rekenwijze
    from recipes.services.calc.pas_toe import som

    procent = som.is_procent(vorm)
    regels = [
        GewensteRegel(
            ingredient_id=r.ingredient_id,
            percentage=r.getal if procent and not r.vast else None,
            amount_grams=r.getal if r.vast or not procent else None,
            input_mode="pct" if procent and not r.vast else "gram",
            is_flour=r.is_flour,
            is_weekwater=r.is_weekwater,
            display_order=r.volgorde,
        )
        for r in sorted(vorm.regels, key=lambda r: r.volgorde)
    ]
    koppels = [
        GewenstKoppel(
            child_recipe_id=k.kind_id,
            role=k.rol,
            is_main_dough_ingredient=k.hoofd,
            percentage=k.getal if k.rekenwijze == Rekenwijze.PCT else None,
            amount_grams=k.getal if k.rekenwijze == Rekenwijze.GRAM else None,
            display_order=k.volgorde,
        )
        for k in vorm.koppels
    ]
    return regels, koppels


def _koppel_rekenwijzen(recipe: Recipe, vorm: Vorm) -> None:
    """De rekenwijze per koppel rechtstreeks uit de vorm (``schrijf_koppels`` maakt hem leeg)."""
    gewenst = {k.kind_id: k.rekenwijze for k in vorm.koppels}
    for rij in RecipeComposition.objects.filter(parent_recipe=recipe):
        if rij.rekenwijze != gewenst.get(rij.child_recipe_id, rij.rekenwijze):
            rij.rekenwijze = gewenst[rij.child_recipe_id]
            rij.save(update_fields=["rekenwijze"])


def schrijf_vorm(
    recipe: Recipe, vorm: Vorm, *, behoud_oude_grammen: bool = False, alleen_recept: bool = False
) -> Verschil:
    """Zet *vorm* in de database: regels, koppels, batch, stuk, aantal, verlies, per batch en de
    rekenwijze (rechtstreeks uit de vorm). Ook de kindvormen (V-kindregel), in één transactie.
    Schrijft alleen het verschil; een vorm gelijk aan ``vorm_van(recipe)`` schrijft niets.
    ``behoud_oude_grammen`` (G8): een regel of koppel waarvan het percentage niet verandert, houdt
    een oude gram ernaast. ``alleen_recept`` (productieopslag, R6f): alleen batch, stuk, aantal,
    verlies, per batch en rekenwijze; regels, koppels en kinderen blijven onaangeroerd.

    # audit: geen gebruikersactie - onderdeel van de opslag die zelf logt

    Raises:
        ValidationError: de vorm hoort niet bij dit recept, of iets hoort bij een andere bakkerij.
    """
    from django.db import transaction

    if vorm.recept_id != recipe.pk or vorm.tenant_id != recipe.tenant_id:
        raise ValidationError("Deze vorm hoort niet bij dit recept.")
    regels, koppels = gewenst_uit_vorm(vorm)
    with transaction.atomic():
        totaal = Verschil()
        for kind in () if alleen_recept else vorm.kinderen:
            kind_recept = Recipe.objects.filter(
                pk=kind.recept_id, tenant_id=recipe.tenant_id
            ).first()
            if kind_recept is None:
                raise ValidationError("Subrecept hoort niet bij deze bakkerij.")
            totaal = _som(totaal, schrijf_vorm(kind_recept, kind))
        if not alleen_recept:
            totaal = _som(
                totaal, schrijf_koppels(recipe, koppels, behoud_oude_grammen=behoud_oude_grammen)
            )
            _koppel_rekenwijzen(recipe, vorm)
            totaal = _som(
                totaal,
                schrijf_regels(
                    recipe,
                    behoud_invoerstand(recipe, regels),
                    behoud_oude_grammen=behoud_oude_grammen,
                ),
            )
        gewenst = {
            "rekenwijze": vorm.rekenwijze,
            "batch_g": vorm.batch_g,
            "final_weight": vorm.stuk,
            "default_quantity": vorm.aantal,
            "production_loss": vorm.productieverlies,
            "bake_loss": vorm.bakverlies,
            "batch_invoer": vorm.per_batch,
        }
        velden = [
            v
            for v in RECEPT_VELDEN
            if _zoals_opgeslagen(Recipe, v, getattr(recipe, v))
            != _zoals_opgeslagen(Recipe, v, gewenst[v])
        ]
        if velden:
            for veld in velden:
                setattr(recipe, veld, gewenst[veld])
            recipe.save(update_fields=[*velden, "updated_at"])
            totaal = _som(totaal, Verschil(bijgewerkt=1))
            if "batch_invoer" in velden and recipe.batch_invoer:
                from recipes.services.productgewicht import kies_bij_per_batch

                kies_bij_per_batch(recipe)  # de regel één keer per gekoppeld product (R14a)
    return totaal


def _som(a: Verschil, b: Verschil) -> Verschil:
    return Verschil(
        bijgewerkt=a.bijgewerkt + b.bijgewerkt,
        toegevoegd=a.toegevoegd + b.toegevoegd,
        verwijderd=a.verwijderd + b.verwijderd,
    )
