"""``vorm_van(recept)``: de vorm van een opgeslagen recept (alleen lezen, ADR-0028).

# audit: geen gebruikersactie - alleen lezen

Tenant-veilig (ADR-0008): een ingrediënt of subrecept van een andere bakkerij is een fout. Grammen
komen alleen uit ``bereken``; hier wordt geen eigen som over percentages gemaakt.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol

from django.core.exceptions import ValidationError
from django.db.models import Count

from recipes.constants import ComponentRole, Rekenwijze
from recipes.services.calc.bereken import scherm_uitkomst
from recipes.services.calc.pas_toe.vorm import (
    BasisdeegInfo,
    KindInfo,
    KoppelVorm,
    RegelVorm,
    Vorm,
)

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.calc.stand import Bron, Stand


class RegelRij(Protocol):
    """Wat de vorm van een ingrediëntregel leest: een rij uit de database of uit een snapshot."""

    @property
    def pk(self) -> Any: ...
    @property
    def ingredient_id(self) -> int: ...
    @property
    def percentage(self) -> Decimal | None: ...
    @property
    def amount_grams(self) -> Decimal | None: ...
    @property
    def is_flour(self) -> bool: ...
    @property
    def is_weekwater(self) -> bool: ...
    @property
    def display_order(self) -> int: ...


class KoppelRij(Protocol):
    """Wat de vorm van een koppeling leest: een rij uit de database of uit een snapshot."""

    @property
    def pk(self) -> Any: ...
    @property
    def child_recipe_id(self) -> int: ...
    @property
    def role(self) -> str: ...
    @property
    def rekenwijze(self) -> str: ...
    @property
    def percentage(self) -> Decimal | None: ...
    @property
    def amount_grams(self) -> Decimal | None: ...
    @property
    def is_main_dough_ingredient(self) -> bool: ...
    @property
    def display_order(self) -> int: ...


def _getal(rekenwijze: str, percentage: Decimal | None, gram: Decimal | None) -> Decimal | None:
    if rekenwijze == Rekenwijze.PCT:
        return percentage
    if rekenwijze == Rekenwijze.GRAM:
        return gram
    return percentage if percentage is not None else gram


_RATIO_KEER = 10_000


def basisdeeg_info(kind: Recipe, standen: Mapping[int, Stand] | None = None) -> BasisdeegInfo:
    """Meel per gram deeg van het basisdeeg, uit ``bereken`` (geen eigen som). Het meel is dat van
    het hoofddeeg zelf, niet van een voordeeg erin: zo leent de motor het
    (``engine._basisdeeg_ratio``). Een basisdeeg zonder batch: op het proefgewicht. ``standen``:
    reken het basisdeeg op zijn eigen stand als die erin staat (R14b), anders op de tabellen.

    Op ``_RATIO_KEER`` keer de batch: de motor rondt per regel af op 0,01 g, en op de eigen batch
    gaf dat een verhouding die 6 op de 10 miljoen afweek (164,0000993 % in plaats van 164 %).
    Op 50x het recept schoof een getypt gewicht daardoor 1 g (463.165 werd 463.166; sinds verlies
    een percentage van het deeg is, 10 dec 2026, zijn de grammen van een basisdeeg zelden rond).
    De verhouding zelf hangt niet van de grootte af."""
    uitkomst, _ = scherm_uitkomst(kind, standen, keer=_RATIO_KEER)
    wortel = next((c for c in uitkomst.components if c.depth == 0), None)
    meel = sum((i.grams for i in wortel.ingredients if i.is_flour), Decimal(0)) if wortel else 0
    totaal = sum((i.grams for c in uitkomst.components for i in c.ingredients), Decimal(0))
    if meel <= 0 or totaal <= 0:
        return BasisdeegInfo(kind_id=kind.pk, meel_per_gram=None)
    return BasisdeegInfo(kind_id=kind.pk, meel_per_gram=meel / totaal)


def batch_uit_motor(recept: Recipe, bron: Bron | None = None) -> Decimal | None:
    """Een recept zonder ``batch_g`` (aangemaakt na R3, tot R11a de schrijvers die zetten): de
    batch die het scherm nu toont (``batch_vullen.batch_van_het_scherm``, dezelfde som als de
    migratie). Leeg als het scherm geen gewicht toont of de motor niets kan rekenen. ``bron``:
    op rijen in het geheugen in plaats van de tabellen (R14b, ``calc/stand.py``)."""
    from recipes.services.calc.batch_vullen import batch_van_het_scherm

    try:
        return batch_van_het_scherm(recept, bron)
    except (ValueError, ArithmeticError, ValidationError):
        return None


def _koppel_rekenwijze(k: KoppelRij) -> str:
    """De vastgelegde rekenwijze, anders wat de velden zeggen: een basisdeeg zonder getal is de
    rest, een koppel zonder getal blijft leeg (het vangnet van de motor, tot R7c)."""
    if k.rekenwijze:
        return k.rekenwijze
    if k.percentage is not None:
        return Rekenwijze.PCT
    if k.amount_grams is not None:
        return Rekenwijze.GRAM
    return Rekenwijze.REST if k.role == ComponentRole.BASISDEEG else Rekenwijze.ONBEPAALD


def _nakomelingen(recept_id: int, tenant_id: int) -> frozenset[int]:
    """Alle recepten onder *recept_id* (één query per laag)."""
    from recipes.models import RecipeComposition

    gezien: set[int] = set()
    laag = {recept_id}
    while laag:
        laag = (
            set(
                RecipeComposition.objects.filter(
                    parent_recipe_id__in=laag, parent_recipe__tenant_id=tenant_id
                ).values_list("child_recipe_id", flat=True)
            )
            - gezien
        )
        gezien |= laag
    return frozenset(gezien)


def kind_info(kind: Recipe, *, met_meel: bool = False) -> KindInfo:
    """Wat ``NieuwKoppel`` over *kind* moet weten: naam, of het een variant is, en wat eronder
    hangt (voor de kringcontrole, zoals ``validate_no_circular_ref``). ``met_meel``: ook het meel
    per gram deeg (voor een basisdeeg, ``basisdeeg_info``)."""
    from recipes.models import RecipeComposition

    basis = (
        RecipeComposition.objects.filter(
            parent_recipe=kind, role=ComponentRole.BASISDEEG, rekenwijze=Rekenwijze.REST
        )
        .select_related("child_recipe")
        .first()
    )
    return KindInfo(
        recept_id=kind.pk,
        tenant_id=kind.tenant_id,
        naam=kind.name,
        variant_van=basis.child_recipe.name if basis is not None else None,
        nakomelingen=_nakomelingen(kind.pk, kind.tenant_id),
        meel_per_gram=basisdeeg_info(kind).meel_per_gram if met_meel else None,
        ouders=RecipeComposition.objects.filter(child_recipe=kind)
        .values("parent_recipe_id")
        .distinct()
        .count(),
    )


def _regel(r: RegelRij, rekenwijze: str, procent: bool) -> RegelVorm:
    vast = procent and r.percentage is None and r.amount_grams is not None
    return RegelVorm(
        sleutel=r.pk,
        ingredient_id=r.ingredient_id,
        getal=r.amount_grams if vast else _getal(rekenwijze, r.percentage, r.amount_grams),
        is_flour=r.is_flour,
        is_weekwater=r.is_weekwater,
        volgorde=r.display_order,
        vast=vast,
    )


def _koppel(k: KoppelRij, ouders: int) -> KoppelVorm:
    rekenwijze = _koppel_rekenwijze(k)
    return KoppelVorm(
        sleutel=k.pk,
        kind_id=k.child_recipe_id,
        rol=k.role,
        rekenwijze=rekenwijze,
        getal=(
            None
            if rekenwijze == Rekenwijze.REST
            else _getal(rekenwijze, k.percentage, k.amount_grams)
        ),
        hoofd=k.is_main_dough_ingredient,
        volgorde=k.display_order,
        ouders=ouders,
    )


def _ouders(koppelingen: Sequence[KoppelRij]) -> dict[int, int]:
    """Per subrecept het aantal ouders (één query, geen als er geen koppels zijn)."""
    from recipes.models import RecipeComposition

    if not koppelingen:
        return {}
    return dict(
        RecipeComposition.objects.filter(
            child_recipe_id__in=[k.child_recipe_id for k in koppelingen]
        )
        .values("child_recipe_id")
        .annotate(n=Count("parent_recipe_id", distinct=True))
        .values_list("child_recipe_id", "n")
    )


def rest_koppel[K: KoppelRij](koppelingen: Sequence[K]) -> K | None:
    """Het basisdeeg als rest (een variant), of geen."""
    return next(
        (
            k
            for k in koppelingen
            if k.role == ComponentRole.BASISDEEG and _koppel_rekenwijze(k) == Rekenwijze.REST
        ),
        None,
    )


def vorm_uit(
    recept: Recipe,
    regels: Sequence[RegelRij],
    koppelingen: Sequence[KoppelRij],
    *,
    ouders: Mapping[int, int],
    basisdeeg: BasisdeegInfo | None,
    rekenwijze: str | None = None,
    kinderen: tuple[Vorm, ...] = (),
) -> Vorm:
    """De vorm uit rijen, zonder database (R14b): de enige plek waar rijen een vorm worden.

    *recept* levert de velden (batch, stuk, aantal, verlies, per batch, rekenwijze en de bakkerij
    voor het standaardverlies); *regels* en *koppelingen* zijn rijen uit de database
    (``vorm_van``) of uit een snapshot (``calc/stand.py``). *basisdeeg*: het meel van het
    basisdeeg als rest (``basisdeeg_info``), leeg zonder basisdeeg.
    """
    basis = rest_koppel(koppelingen)
    tenant = recept.tenant
    rekenwijze = rekenwijze or recept.rekenwijze
    procent = rekenwijze == Rekenwijze.PCT or basis is not None
    return Vorm(
        recept_id=recept.pk,
        tenant_id=recept.tenant_id,
        rekenwijze=rekenwijze,
        regels=tuple(_regel(r, rekenwijze, procent) for r in regels),
        koppels=tuple(_koppel(k, ouders.get(k.child_recipe_id, 1)) for k in koppelingen),
        batch_g=recept.batch_g,
        stuk=recept.final_weight,
        aantal=recept.default_quantity or 1,
        productieverlies=recept.production_loss,
        bakverlies=recept.bake_loss,
        standaardverlies=(tenant.default_production_loss, tenant.default_bake_loss),
        per_batch=recept.batch_invoer,
        basisdeeg=basisdeeg if basis is not None else None,
        kinderen=kinderen,
    )


def vorm_van(
    recept: Recipe,
    *,
    met_kinderen: bool = False,
    rekenwijze: str | None = None,
    ook_gedeeld: bool = False,
) -> Vorm:
    """Lees de vorm van *recept* uit de database. ``met_kinderen``: ook de vormen van de
    subrecepten met één ouder (V-kindregel), één laag diep; ``ook_gedeeld`` ook die van een
    gedeeld subrecept (in een proef, O3a). ``rekenwijze``: lees het deeg alsof
    het deze rekenwijze heeft (een deeg waarvan de rekenwijze nog leeg is, R6e).

    Raises:
        ValidationError: een ingrediënt of subrecept hoort bij een andere bakkerij.
    """
    from recipes.models import RecipeComposition

    regels = list(
        recept.recipe_ingredients.select_related("ingredient").order_by("display_order", "pk")
    )
    koppelingen = list(
        RecipeComposition.objects.filter(parent_recipe=recept)
        .select_related("child_recipe")
        .order_by("display_order", "pk")
    )
    if any(r.ingredient.tenant_id != recept.tenant_id for r in regels) or any(
        k.child_recipe.tenant_id != recept.tenant_id for k in koppelingen
    ):
        raise ValidationError("Het recept gebruikt iets van een andere bakkerij.")
    ouders = _ouders(koppelingen)
    basis = rest_koppel(koppelingen)
    kinderen = tuple(
        vorm_van(k.child_recipe)
        for k in koppelingen
        if met_kinderen
        and (ook_gedeeld or ouders.get(k.child_recipe_id, 1) == 1)
        and k is not basis
    )
    return vorm_uit(
        recept,
        regels,
        koppelingen,
        ouders=ouders,
        basisdeeg=basisdeeg_info(basis.child_recipe) if basis is not None else None,
        rekenwijze=rekenwijze,
        kinderen=kinderen,
    )


def vorm_na_herstel(vorm: Vorm, batch: Callable[[], Decimal | None] | None) -> Vorm | None:
    """Wat herstel na het lezen van de rijen met de vorm doet (zonder database): ``None`` als het
    deeg niet eenduidig is; *batch* (de batch die het scherm op de rijen toont) als de bron geen
    batch had; per batch volgt het stuk uit de batch."""
    from recipes.services.calc.pas_toe.stuk import stuk_volgt

    if vorm.basisdeeg is None and vorm.rekenwijze not in (Rekenwijze.PCT, Rekenwijze.GRAM):
        return None
    if batch is not None:
        vorm = replace(vorm, batch_g=batch())
    return stuk_volgt(vorm) if vorm.per_batch else vorm


def vorm_uit_rijen(recept: Recipe, *, batch_van_scherm: bool) -> Vorm | None:
    """De vorm van rijen die letterlijk zijn weggezet (herstel, goldens, seeds, demo en de kopie
    van een bakkerij; R6g, R11c): per regel één getal. ``batch_van_scherm``: de batch is die het
    scherm op deze rijen toont (``batch_uit_motor``), anders die van het recept. Per batch volgt
    het stuk uit de batch.

    ``None``: het deeg is niet eenduidig; de rijen blijven letterlijk staan (tot R7c).
    """
    # Vers, met de bakkerij: het standaardverlies kan sinds het laden van *recept* veranderd zijn.
    recept = type(recept).objects.select_related("tenant").get(pk=recept.pk)
    return vorm_na_herstel(
        vorm_van(recept), (lambda: batch_uit_motor(recept)) if batch_van_scherm else None
    )
