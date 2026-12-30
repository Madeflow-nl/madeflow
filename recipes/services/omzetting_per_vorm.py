"""Omzetting per vorm (COMMIT_R7c): elk deeg dat niet eenduidig is krijgt een rekenwijze.

De regel per vorm (besloten door de productowner, 9 dec 2026, via de sessie-manager; overzicht in
``VOOR_PO.md`` punt 1). Telkens komen de getallen uit het scherm van nu (de standaardbatch):

- **1, 1b, 2** (procentdeeg met eigen meel, koppel zonder percentage): het koppel krijgt als
  percentage het gewicht van zijn tak gedeeld door het meel; bestaande percentages blijven. Weegt
  de tak 0 g (1b), dan 0 %, met een melding op het receptscherm. Ook een koppel met een vast
  gewicht (2). Het voordeeg zit daarna in de batch en schaalt mee.
- **3, 4** (percentages zonder eigen meel; koppel zonder hoeveelheid in een gramdeeg): een
  gramdeeg met de grammen van het scherm; elk koppel het gewicht van zijn tak.
- **5, 6** (variant met een eigen regel of koppel zonder percentage): alles als percentage van het
  eigen meel van het basisdeeg (5), of van het hele basisdeeg als dat geen meel heeft (6).
- **7** (het basisdeeg weegt op het scherm niets): niet om te zetten; opslaan weigert.

Daarna ``batch_g`` = het totaal van het scherm, ``leg_rekenwijze_vast`` en per regel één getal.
Een leeg recept wordt een gramdeeg van 0 g (``bepaal`` blijft het leeg noemen, zodat een nieuw
recept nog alles kan worden). Wat in geen vorm past, blijft met de reden staan.

Het scherm blijft per eigen regel en per tak op 0,01 g. Binnen een geneste tak (een brood met een
voordeeg dat zelf een desem heeft) mogen de regels schuiven: het voordeeg rekent daar voortaan
zoals op zijn eigen scherm (productowner 9 dec, "a"); ``genest_g`` meldt hoeveel.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from core.services.activity_log import log_activity
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.batch_vullen import motor_koppelgewichten
from recipes.services.calc.bereken import scherm_uitkomst
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze, leg_rekenwijze_vast

if TYPE_CHECKING:
    from recipes.services.recipe_calc import CalculationResult

_PCT = Decimal("0.0000001")
_BATCH = Decimal("0.0001")
GRENS = Decimal("0.01")

VORM_7 = (
    "Het basisdeeg krijgt zo geen gewicht. Geef elke eigen regel een percentage van het "
    "meel in het basisdeeg."
)
BUITEN = "niet gevraagd"
_PROCENTDEEG = "koppeling zonder percentage in een deeg met percentages"
_ZONDER_MEEL = "percentages zonder eigen meel"
_GRAM_KOPPEL = "koppeling zonder hoeveelheid"
_VARIANT = (
    "eigen regel zonder percentage naast een basisdeeg",
    "koppeling zonder percentage naast een basisdeeg",
)


@dataclass
class Omzetting:
    """Per recept: de vorm, wat er gebeurde en het grootste verschil op het scherm."""

    recept_id: int
    naam: str
    vorm: str = ""
    omgezet: bool = False
    reden: str = ""
    max_verschil_g: Decimal = Decimal("0")
    max_regel: str = ""
    genest_g: Decimal = Decimal("0")
    genest_regel: str = ""
    eenduidig: bool = True
    batch_voor: Decimal | None = None
    batch_na: Decimal | None = None
    # Het scherm was vóór de omzetting te rekenen en erna niet: niet te meten, dus niet schrijven
    # (koude blik dff5e9997 L1: het verschil bleef 0 en er werd toch geschreven).
    niet_te_meten: bool = False

    @property
    def verschuift(self) -> bool:
        """Een eigen regel of het totaal van een tak verder dan ``GRENS``, of niet te meten."""
        return self.niet_te_meten or self.max_verschil_g > GRENS

    @property
    def blijft_staan(self) -> bool:
        """Niet omgezet en nog steeds niet eenduidig: een vorm die niet besloten is, vorm 7 of
        een recept dat niet door te rekenen is (koude blik dff5e9997 L2: telde niet als
        overgeslagen)."""
        return not self.omgezet and not self.eenduidig

    def meet(self, voor: dict[str, Decimal], na: dict[str, Decimal]) -> None:
        def deel(d: dict[str, Decimal], genest: bool) -> dict[str, Decimal]:
            return {k: v for k, v in d.items() if (k[0] not in "-t") == genest}

        self.max_verschil_g, self.max_regel = _verschil(deel(voor, False), deel(na, False))
        self.genest_g, self.genest_regel = _verschil(deel(voor, True), deel(na, True))


def scherm_per_regel(recept: Recipe) -> dict[str, Decimal]:
    """Het scherm per regel (``ouder>recept>regel#id``, eigen regels ``-``) en per tak
    (``tak>kind``: het gewicht van de hele tak onder elk koppel van *recept*)."""
    uitkomst, _ = scherm_uitkomst(recept)
    uit: dict[str, Decimal] = {}
    for comp in uitkomst.components:
        for ing in comp.ingredients:
            sleutel = (
                f"{comp.parent_recipe_id or '-'}>{comp.recipe_name}>"
                f"{ing.ingredient_name}#{ing.regel_id or ing.ingredient_id}"
            )
            uit[sleutel] = uit.get(sleutel, Decimal(0)) + ing.grams
    for kind, gram in motor_koppelgewichten(uitkomst, recept.pk).items():
        uit[f"tak>{kind}"] = gram
    return uit


def _verschil(voor: dict[str, Decimal], na: dict[str, Decimal]) -> tuple[Decimal, str]:
    groot, regel = Decimal(0), ""
    for sleutel in set(voor) | set(na):
        d = abs(na.get(sleutel, Decimal(0)) - voor.get(sleutel, Decimal(0)))
        if d > groot:
            groot, regel = d, sleutel
    return groot, regel


def _koppels(recept: Recipe) -> list[RecipeComposition]:
    return list(
        RecipeComposition.objects.filter(parent_recipe=recept)
        .select_related("child_recipe")
        .order_by("display_order", "pk")
    )


def _is_rest(koppel: RecipeComposition) -> bool:
    return (
        koppel.role == ComponentRole.BASISDEEG
        and koppel.percentage is None
        and koppel.amount_grams is None
    )


def _eigen_grammen(uitkomst: CalculationResult, recept_id: int) -> dict[int, Decimal]:
    return {
        ing.regel_id: ing.grams
        for comp in uitkomst.components
        if comp.recipe_id == recept_id and not comp.parent_recipe_id
        for ing in comp.ingredients
        if ing.regel_id is not None
    }


@dataclass(frozen=True)
class Plan:
    """De vorm, de regel en het scherm van nu (``basis``: de noemer van de percentages)."""

    vorm: str
    reden: str
    scherm: CalculationResult | None = None
    basis: Decimal = Decimal(0)


def herken_vorm(recept: Recipe) -> tuple[str, str]:
    """(vorm, reden); vorm leeg als het deeg eenduidig is of in geen besloten vorm past."""
    plan = plan_voor(recept)
    return plan.vorm, plan.reden


def _procentdeeg(recept: Recipe, reden: str) -> Plan:
    scherm, _ = scherm_uitkomst(recept)
    leeg = [k for k in _koppels(recept) if k.percentage is None]
    tak = motor_koppelgewichten(scherm, recept.pk)
    if any(tak.get(k.child_recipe_id, Decimal(0)) <= 0 for k in leeg):
        vorm = "1b"
    else:
        vorm = "2" if any(k.amount_grams is not None for k in leeg) else "1"
    eigen = _eigen_grammen(scherm, recept.pk)
    meel = next(
        r
        for r in recept.recipe_ingredients.order_by("display_order", "pk")
        if r.is_flour and r.percentage
    )
    assert meel.percentage is not None
    return Plan(vorm, reden, scherm, eigen.get(meel.pk, Decimal(0)) / meel.percentage * 100)


def _variant(recept: Recipe, reden: str) -> Plan:
    scherm, _ = scherm_uitkomst(recept)
    rest = next(k for k in _koppels(recept) if _is_rest(k))
    if rest.child_recipe.recipe_ingredients.filter(is_flour=True).exists():
        vorm = "5"
        knoop = next(
            (
                c
                for c in scherm.components
                if c.recipe_id == rest.child_recipe_id and c.parent_recipe_id == recept.pk
            ),
            None,
        )
        ingr = knoop.ingredients if knoop else ()
        basis = sum((i.grams for i in ingr if i.is_flour), Decimal(0))
    else:
        vorm = "6"
        basis = motor_koppelgewichten(scherm, recept.pk).get(rest.child_recipe_id, Decimal(0))
    if basis <= 0:
        return Plan("7", "het basisdeeg weegt op het scherm niets")
    return Plan(vorm, reden, scherm, basis)


def plan_voor(recept: Recipe) -> Plan:
    reden = afgeleide_rekenwijze(recept).reden
    if not reden:
        return Plan("", "eenduidig")
    if reden == _PROCENTDEEG:
        return _procentdeeg(recept, reden)
    if reden in (_ZONDER_MEEL, _GRAM_KOPPEL):
        return Plan("3" if reden == _ZONDER_MEEL else "4", reden, scherm_uitkomst(recept)[0])
    if reden in _VARIANT:
        return _variant(recept, reden)
    if reden == "leeg recept":
        return Plan("leeg", reden)
    return Plan("", f"andere vorm: {reden}")


def _pct(gram: Decimal, basis: Decimal) -> Decimal:
    return (gram / basis * 100).quantize(_PCT)


def _naar_procent(recept: Recipe, plan: Plan, *, alles: bool) -> None:
    """Koppels zonder percentage (vorm 1, 1b, 2) of alles behalve de rest (5, 6): de gram van nu
    als percentage van ``plan.basis``."""
    assert plan.scherm is not None
    if alles:
        eigen = _eigen_grammen(plan.scherm, recept.pk)
        for regel in recept.recipe_ingredients.all():
            regel.percentage = _pct(eigen.get(regel.pk, Decimal(0)), plan.basis)
            regel.save(update_fields=["percentage"])
    tak = motor_koppelgewichten(plan.scherm, recept.pk)
    for koppel in _koppels(recept):
        if _is_rest(koppel) or (koppel.percentage is not None and not alles):
            continue
        koppel.percentage = _pct(tak.get(koppel.child_recipe_id, Decimal(0)), plan.basis)
        koppel.save(update_fields=["percentage"])


def _naar_gram(recept: Recipe, plan: Plan) -> None:
    """Vorm 3 en 4: een gramdeeg met de grammen van het scherm."""
    assert plan.scherm is not None
    eigen = _eigen_grammen(plan.scherm, recept.pk)
    for regel in recept.recipe_ingredients.all():
        regel.amount_grams, regel.percentage = eigen.get(regel.pk, Decimal(0)), None
        regel.save(update_fields=["amount_grams", "percentage"])
    tak = motor_koppelgewichten(plan.scherm, recept.pk)
    for koppel in _koppels(recept):
        koppel.amount_grams = tak.get(koppel.child_recipe_id, Decimal(0))
        koppel.percentage = None
        koppel.save(update_fields=["amount_grams", "percentage"])


def _een_getal_per_regel(recept: Recipe) -> None:
    """Per regel één getal, zoals een herstel de rijen wegzet (``zet_rijen_als_vorm``)."""
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.lezen import vorm_uit_rijen
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetVorm
    from recipes.services.calc.schrijf import schrijf_vorm

    vorm = vorm_uit_rijen(recept, batch_van_scherm=False)
    if vorm is None:
        return
    uitkomst = pas_toe(vorm, ZetVorm(vorm))
    if isinstance(uitkomst, Geweigerd):
        raise ValueError(uitkomst.melding)
    schrijf_vorm(recept, uitkomst)
    recept.refresh_from_db()


def _regels_nu(recept: Recipe) -> dict[str, list[list[str | None]]]:
    """De getallen van de regels en koppelingen vóór de omzetting, voor de audit trail: zo is
    een omzetting zonder backup terug te zetten (koude blik dff5e9997 L3)."""

    def tekst(waarde: Decimal | None) -> str | None:
        return None if waarde is None else str(waarde)

    return {
        "regels": [
            [str(r.pk), tekst(r.amount_grams), tekst(r.percentage), r.input_mode]
            for r in recept.recipe_ingredients.order_by("pk")
        ],
        "koppels": [
            [str(k.pk), tekst(k.amount_grams), tekst(k.percentage), k.rekenwijze]
            for k in _koppels(recept)
        ],
    }


def _log(recept: Recipe, actor: Any, changes: dict[str, Any]) -> None:
    log_activity(
        tenant=recept.tenant,
        actor=actor,
        action="recipe_rekenwijze_omgezet",
        target_type="recipe",
        target_id=recept.pk,
        target_label=recept.name[:200],
        changes=changes,
    )


def _zonder_scherm(recept: Recipe, plan: Plan, actor: Any, uit: Omzetting) -> Omzetting:
    """Een leeg recept, een eenduidig deeg of een vorm die blijft: alleen de rekenwijze."""
    oud = recept.rekenwijze
    if plan.vorm == "leeg":
        # Alleen de eerste keer: een leeg recept dat al een gramdeeg is, telt niet elke run
        # opnieuw als omgezet (koude blik dff5e9997, vraag 3).
        if oud != "gram":
            Recipe.objects.filter(pk=recept.pk, tenant__pk=recept.tenant_id).update(
                rekenwijze="gram"
            )
            _log(recept, actor, {"vorm": [None, "leeg"], "rekenwijze": [oud, "gram"]})
            uit.omgezet = True
        uit.eenduidig = True
    else:
        uit.eenduidig = plan.reden in ("eenduidig", BUITEN)
        if plan.reden == "eenduidig" and not oud:
            nieuw = leg_rekenwijze_vast(
                recept
            ).recept  # eenduidig, nog niet vastgelegd: geen gram anders
            if nieuw != oud:
                _log(recept, actor, {"rekenwijze": [oud, nieuw]})
    uit.batch_na = recept.batch_g
    return uit


def pas_toe_op(recept: Recipe, plan: Plan, actor: Any) -> Omzetting:
    recept.refresh_from_db()
    uit = Omzetting(recept.pk, recept.name, plan.vorm, reden=plan.reden, batch_voor=recept.batch_g)
    if plan.scherm is None:
        return _zonder_scherm(recept, plan, actor, uit)
    voor = _regels_nu(recept)
    if plan.vorm in ("3", "4"):
        _naar_gram(recept, plan)
    else:
        _naar_procent(recept, plan, alles=plan.vorm in ("5", "6"))
    totaal = sum(
        (i.grams for c in plan.scherm.components for i in c.ingredients), Decimal(0)
    ).quantize(_BATCH)
    Recipe.objects.filter(pk=recept.pk, tenant__pk=recept.tenant_id).update(batch_g=totaal or None)
    recept.batch_g = totaal or None
    uit.eenduidig = leg_rekenwijze_vast(recept).eenduidig
    if uit.eenduidig:
        _een_getal_per_regel(recept)
    uit.omgezet, uit.batch_na = True, recept.batch_g
    _log(
        recept,
        actor,
        {
            "vorm": [None, plan.vorm],
            "batch_g": [str(uit.batch_voor), str(totaal)],
            "voor": [voor, None],
        },
    )
    return uit


def maak_eenduidig(recept: Recipe, *, actor: Any = None) -> None:
    """Na het opslaan van een deeg dat niet eenduidig is: zet het om met de regel van zijn vorm.

    Raises:
        ValidationError: vorm 7 (het basisdeeg krijgt geen gewicht), in bakkerstaal.
    """
    if afgeleide_rekenwijze(recept).eenduidig:
        return
    plan = plan_voor(recept)
    if plan.vorm == "7":
        raise ValidationError(VORM_7)
    if plan.scherm is not None:
        pas_toe_op(recept, plan, actor)
