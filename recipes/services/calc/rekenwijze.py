"""De rekenwijze van een deeg en zijn koppelingen (ADR-0027).

`bepaal` is de zuivere regel: uit de gevulde velden van de regels en koppelingen volgt welke
modus de rekenmotor nu kiest, en of het deeg eenduidig is. Eenduidig betekent dat alle regels
en koppelingen bij die modus passen, zodat het vastleggen van de rekenwijze geen gram verandert.
Is een deeg niet eenduidig, dan blijft de rekenwijze leeg en rekent de motor zoals voorheen.

De datamigratie die bestaande recepten vult draagt een bevroren kopie van `bepaal`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from recipes.constants import ComponentRole, Rekenwijze
from recipes.models import Recipe, RecipeComposition


@dataclass(frozen=True)
class Regel:
    """Wat `bepaal` van een ingrediëntregel moet weten."""

    percentage: Decimal | None
    amount_grams: Decimal | None
    is_flour: bool


@dataclass(frozen=True)
class Koppel:
    """Wat `bepaal` van een koppeling moet weten."""

    role: str
    percentage: Decimal | None
    amount_grams: Decimal | None
    kind_heeft_eigen_meel: bool


@dataclass(frozen=True)
class Uitkomst:
    """De rekenwijze van het deeg en per koppeling (zelfde volgorde als de invoer).

    `reden` is gevuld als het deeg niet eenduidig is; de rekenwijzen zijn dan leeg.
    """

    recept: str
    koppels: tuple[str, ...]
    reden: str = ""

    @property
    def eenduidig(self) -> bool:
        return not self.reden


def _niet(koppels: list[Koppel], reden: str) -> Uitkomst:
    return Uitkomst(
        recept=Rekenwijze.ONBEPAALD,
        koppels=tuple(Rekenwijze.ONBEPAALD for _ in koppels),
        reden=reden,
    )


def _is_rest(koppel: Koppel) -> bool:
    return (
        koppel.role == ComponentRole.BASISDEEG
        and koppel.percentage is None
        and koppel.amount_grams is None
    )


def _variant(regels: list[Regel], koppels: list[Koppel]) -> Uitkomst:
    """Een deeg met een basisdeeg als rest: eigen regels en soakers als percentage van het
    meel van het basisdeeg."""
    rest = [k for k in koppels if _is_rest(k)]
    if len(rest) != 1:
        return _niet(koppels, "meer dan één basisdeeg als rest")
    # Een basisdeeg zonder eigen meel mag (vorm 6, R7c): de extra's zijn dan een percentage van
    # het hele basisdeeg (de motor, regel V-variant-zm).
    if any(r.percentage is None for r in regels):
        return _niet(koppels, "eigen regel zonder percentage naast een basisdeeg")
    if any(k.percentage is None for k in koppels if not _is_rest(k)):
        return _niet(koppels, "koppeling zonder percentage naast een basisdeeg")
    return Uitkomst(
        recept=Rekenwijze.PCT,
        koppels=tuple(Rekenwijze.REST if _is_rest(k) else Rekenwijze.PCT for k in koppels),
    )


def _procentdeeg(regels: list[Regel], koppels: list[Koppel]) -> Uitkomst:
    """Een deeg waar de motor nu de procentmodus kiest (som van percentages groter dan nul)."""
    if not any(r.is_flour and r.percentage for r in regels):
        return _niet(koppels, "percentages zonder eigen meel")
    if any(r.percentage is None for r in regels):
        return _niet(koppels, "regel zonder percentage in een deeg met percentages")
    if any(k.percentage is None for k in koppels):
        return _niet(koppels, "koppeling zonder percentage in een deeg met percentages")
    return Uitkomst(recept=Rekenwijze.PCT, koppels=tuple(Rekenwijze.PCT for _ in koppels))


def _gramdeeg(regels: list[Regel], koppels: list[Koppel]) -> Uitkomst:
    """Een deeg zonder percentages: alles schaalt naar verhouding."""
    if not regels and not koppels:
        return _niet(koppels, "leeg recept")
    if any(r.amount_grams is None for r in regels):
        return _niet(koppels, "regel zonder hoeveelheid")
    if any(k.amount_grams is None for k in koppels):
        return _niet(koppels, "koppeling zonder hoeveelheid")
    return Uitkomst(recept=Rekenwijze.GRAM, koppels=tuple(Rekenwijze.GRAM for _ in koppels))


def bepaal(regels: list[Regel], koppels: list[Koppel]) -> Uitkomst:
    """De rekenwijze die de motor nu kiest, of leeg met de reden als het deeg niet eenduidig is."""
    if any(_is_rest(k) for k in koppels):
        return _variant(regels, koppels)
    nul = Decimal("0")
    som_pct = sum((r.percentage or nul for r in regels), nul) + sum(
        (k.percentage or nul for k in koppels), nul
    )
    return _procentdeeg(regels, koppels) if som_pct > nul else _gramdeeg(regels, koppels)


def _koppelingen(recipe: Recipe) -> list[RecipeComposition]:
    return list(
        RecipeComposition.objects.filter(parent_recipe=recipe)
        .select_related("child_recipe")
        .order_by("display_order", "pk")
    )


def _bepaal_voor(recipe: Recipe, koppelingen: list[RecipeComposition]) -> Uitkomst:
    regels = [
        Regel(percentage=ri.percentage, amount_grams=ri.amount_grams, is_flour=ri.is_flour)
        for ri in recipe.recipe_ingredients.all()
    ]
    koppels = [
        Koppel(
            role=c.role,
            percentage=c.percentage,
            amount_grams=c.amount_grams,
            kind_heeft_eigen_meel=c.child_recipe.recipe_ingredients.filter(is_flour=True).exists(),
        )
        for c in koppelingen
    ]
    return bepaal(regels, koppels)


def afgeleide_rekenwijze(recipe: Recipe) -> Uitkomst:
    """`bepaal` voor een opgeslagen recept."""
    return _bepaal_voor(recipe, _koppelingen(recipe))


def leg_rekenwijze_vast(recipe: Recipe) -> Uitkomst:
    """Zet de rekenwijze van *recipe* en zijn koppelingen naar de stand van de rijen.

    Aanroepen na elke schrijfactie op regels of koppelingen. Niet eenduidig = leeg (de motor
    raadt dan zoals voorheen). Verandert alleen wat afwijkt en raakt `updated_at` niet.
    """
    koppelingen = _koppelingen(recipe)
    uitkomst = _bepaal_voor(recipe, koppelingen)
    # Vergelijk met de database, niet met het object in het geheugen: dat kan achterlopen
    # (admin, een aanroeper die het recept eerder laadde). Een UPDATE die niets raakt is goedkoop.
    Recipe.objects.filter(pk=recipe.pk, tenant_id=recipe.tenant_id).exclude(
        rekenwijze=uitkomst.recept
    ).update(rekenwijze=uitkomst.recept)
    recipe.rekenwijze = uitkomst.recept
    for koppeling, wijze in zip(koppelingen, uitkomst.koppels, strict=True):
        if koppeling.rekenwijze != wijze:
            RecipeComposition.objects.filter(pk=koppeling.pk).update(rekenwijze=wijze)
    return uitkomst
