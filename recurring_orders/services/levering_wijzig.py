"""Wijzig geldt ook voor de bestelling die al klaarstaat (PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING, beslissing 8).

"Dat is het hele punt": wie op dinsdag zijn vaste bestelling van 2 naar 3 baguettes
zet, verwacht er donderdag al 3, als die bestelling nog te wijzigen is. Na de cutoff
geldt de wijziging vanaf de keer erna, zoals altijd.

Het verschil gaat per regel naar de order, waarbij een regel product plus opties plus
tekst is (keuze 3 okt 2026, 3b: "2x Brood gesneden" naar 3 hoort "3x Brood
gesneden" te geven, niet "+1 Brood"). Erbij via hetzelfde pad als een eenmalige extra
(cadeau, capaciteit, prijs, samenvoegen), met de opties en tekst van de vaste regel;
eraf alleen van het vaste deel van regels met dezelfde opties en tekst. Wat een
eenmalige extra in een regel zette, blijft staan (extra's hebben geen opties of tekst).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext

from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.services.extra_in_order import (
    BestellingLigtVastError,
    _regel_erbij,
    _vergrendel,
    _verlaag_of_verwijder,
)

if TYPE_CHECKING:
    from orders.models import Order


#: Een regel van de vaste bestelling: product, gesorteerde optie-ids, tekst ("" = geen).
Sleutel = tuple[int, tuple[int, ...], str]


def _sleutel(regel: dict[str, Any]) -> Sleutel:
    """Sleutel van een snapshot-regel (`template_regels.regels_snapshot`); oude vorm = kaal."""
    ids = tuple(sorted(int(i) for i in regel.get("option_ids") or []))
    return (int(regel["product_id"]), ids, str(regel.get("custom_text") or ""))


def _regel_sleutel(regel: Any) -> Sleutel:
    from recurring_orders.services.generate import _extract_option_ids

    ids = tuple(sorted(_extract_option_ids(regel.selected_options)))
    return (regel.product_id, ids, regel.custom_text or "")


def _kaal(sleutel: Sleutel) -> bool:
    """Zonder opties en tekst: alleen daar kunnen eenmalige extra's in zitten."""
    return not sleutel[1] and not sleutel[2]


def _stand(regels: list[dict[str, Any]]) -> Counter[Sleutel]:
    stand = Counter[Sleutel]()
    for regel in regels:
        stand[_sleutel(regel)] += int(regel["quantity"])
    return stand


def _verschil(oud: list[dict[str, Any]], nieuw: list[dict[str, Any]]) -> dict[Sleutel, int]:
    """Per regel: nieuw aantal min oud aantal, alleen waar het verschilt."""
    oude, nieuwe = _stand(oud), _stand(nieuw)
    return {k: nieuwe[k] - oude[k] for k in set(oude) | set(nieuwe) if nieuwe[k] != oude[k]}


def _extra_totaal(order: Order, product_id: int) -> int:
    """Alle eenmalige extra's van dit product in de order: van de kaart én van de generator.

    De generator vult geen `consumed_order_line` in; die extra's tellen dus via
    `consumed_order` + product, niet via de regel (koude blik ronde 2, bevinding 1).
    """
    from django.db.models import Sum

    totaal: int = (
        ScheduleExtraLine.objects.for_tenant(order.tenant)
        .filter(consumed_order=order, product_id=product_id)
        .aggregate(totaal=Sum("quantity"))["totaal"]
        or 0
    )
    return totaal


def _eigenaar(product_id: int, bekend: set[Sleutel]) -> Sleutel | None:
    """Bij welke vaste regel een orderregel hoort die op geen enkele vaste regel lijkt.

    Een klaarstaande regel kan andere opties hebben dan de vaste (optie was inactief
    bij het maken, of de balie paste hem aan). Die telt mee bij de kale vaste regel
    van dat product, anders bij de eerste; anders kreeg hij het hele aantal er nog
    eens bij (koude blik 3 okt, bevinding 5).
    """
    eigen = sorted(k for k in bekend if k[0] == product_id)
    if not eigen:
        return None
    kaal = [k for k in eigen if _kaal(k)]
    return kaal[0] if kaal else eigen[0]


def _regels_van(
    order: Order, sleutel: Sleutel, bekend: set[Sleutel], *, vergrendel: bool = False
) -> list[Any]:
    qs = order.lines.filter(product_id=sleutel[0])
    if vergrendel:
        qs = qs.select_for_update()
    wees = _eigenaar(sleutel[0], bekend) == sleutel
    return sorted(
        (
            r
            for r in qs
            if _regel_sleutel(r) == sleutel or (wees and _regel_sleutel(r) not in bekend)
        ),
        # Eerst de regels die precies passen, dan pas de afwijkende.
        key=lambda r: (_regel_sleutel(r) != sleutel, r.pk),
    )


def _extra_in(order: Order, product_id: int, regels: list[Any]) -> int:
    """De eenmalige extra's die in deze regels kunnen zitten: alleen als er een kale bij is.

    Extra's zijn altijd kaal. Neemt een vaste regel met optie een kale orderregel
    over (`_eigenaar`), dan zit de extra daarin en hoort hij afgetrokken te worden
    (koude blik ronde 2, bevinding D).
    """
    if not any(_kaal(_regel_sleutel(r)) for r in regels):
        return 0
    return _extra_totaal(order, product_id)


def _vast_deel(order: Order, sleutel: Sleutel, bekend: set[Sleutel]) -> int:
    """Hoeveel van deze regel in de order niet van een eenmalige extra is."""
    regels = _regels_van(order, sleutel, bekend)
    totaal: int = sum(r.quantity for r in regels)
    return max(totaal - _extra_in(order, sleutel[0], regels), 0)


def _haal_vast_deel_af(
    order: Order,
    sleutel: Sleutel,
    bekend: set[Sleutel],
    aantal: int,
    actor_user: Any | None,
    actor_type: str,
) -> None:
    """Haal `aantal` stuks van het vaste deel van de regels met deze sleutel af.

    Nooit van het eenmalige deel: een kaart-extra zit vast aan zijn regel
    (`consumed_order_line`), en in totaal blijft er minstens zoveel over als alle
    extra's samen (ook die van de generator, zonder regel). Extra's hebben geen
    opties of tekst, dus alleen een kale regel draagt ze.
    """
    from django.db.models import Sum

    regels = _regels_van(order, sleutel, bekend, vergrendel=True)
    over = sum(r.quantity for r in regels)
    extra_totaal = _extra_in(order, sleutel[0], regels)
    rest = aantal
    for regel in regels:
        if rest <= 0:
            break
        vast_aan_regel = (
            ScheduleExtraLine.objects.for_tenant(order.tenant)
            .filter(consumed_order_line=regel)
            .aggregate(totaal=Sum("quantity"))["totaal"]
            or 0
        )
        eraf = min(regel.quantity - vast_aan_regel, rest, over - extra_totaal)
        if eraf > 0:
            _verlaag_of_verwijder(order, regel, eraf, actor_user, actor_type)
            rest -= eraf
            over -= eraf


def _label(sleutel: Sleutel) -> str:
    """Voor de log: product-id, optie-ids, en of er tekst is (de tekst zelf niet)."""
    pid, ids, tekst = sleutel
    label = str(pid) + (f"+{','.join(str(i) for i in ids)}" if ids else "")
    return label + (" (tekst)" if tekst else "")


@dataclass(frozen=True)
class KlaarstaandResultaat:
    """Wat een Wijzig met de klaarstaande bestelling deed.

    `toegepast` False betekent: de vaste bestelling is wel gewijzigd, maar deze
    bestelling kon de wijziging niet dragen (`reden`, bijv. dagcap vol) en blijft
    zoals hij was; de wijziging geldt vanaf de keer erna (koude blik ronde 3).
    """

    order: Order
    datum: date
    toegepast: bool
    reden: str = ""


#: Weigeringen waarbij de klaarstaande bestelling blijft staan en de vaste wel wijzigt.
def _terugval_fouten() -> tuple[type[Exception], ...]:
    from orders.services.order_edit import OrderEditNotAllowed
    from recurring_orders.services.extra_lines import ProductNietLeverbaarError
    from recurring_orders.services.template_edit import (
        CapacityExceededError,
        InvalidProductForTemplateError,
    )

    return (
        CapacityExceededError,
        ProductNietLeverbaarError,
        InvalidProductForTemplateError,
        OrderEditNotAllowed,
    )


def pas_regels_toe_op_klaarstaande(
    schedule: OrderSchedule,
    oud: list[dict[str, Any]],
    nieuw: list[dict[str, Any]],
    *,
    actor_user: Any | None,
    actor_type: str,
) -> KlaarstaandResultaat | None:
    """Breng de klaarstaande bestelling naar de nieuwe stand van de vaste regels.

    Contract:
        - Alleen als de eerstvolgende te wijzigen levering klaarstaat en aan te
          vullen is; onder een grendel opnieuw getoetst. Anders None: de order
          blijft zoals hij is (de wijziging geldt vanaf de keer erna).
        - Per gewijzigde regel (product, opties, tekst; `oud`/`nieuw` in de vorm van
          `regels_snapshot`) gaat het vaste deel naar de nieuwe stand (niet oud
          plus verschil). Erbij met de deur-checks van een extra; eraf alleen van
          het vaste deel (eenmalige extra's blijven).
        - Kan de order het niet dragen (capaciteit, leverbaarheid, cadeau), dan
          wordt alleen de order teruggedraaid (savepoint) en komt de reden terug;
          de vaste bestelling blijft gewijzigd (besluit koude blik ronde 3).
        - Logt `recurring_template_applied_to_order` als hij is toegepast.
    """
    from core.services.activity_log import log_activity
    from recurring_orders.services.levering import eerstvolgende_levering

    verschil = _verschil(oud, nieuw)
    levering = eerstvolgende_levering(schedule)
    if not verschil or levering.doel is None or not levering.doel_aan_te_vullen:
        return None
    try:
        order = _vergrendel(schedule, levering.doel)
    except BestellingLigtVastError:
        return None
    datum = levering.doel_datum or levering.datum
    try:
        with transaction.atomic():
            breng_regels_naar_stand(
                order, schedule, oud, nieuw, datum, actor_user=actor_user, actor_type=actor_type
            )
            order.recalculate_totals()
    except _terugval_fouten() as err:
        order.refresh_from_db()
        return KlaarstaandResultaat(order=order, datum=datum, toegepast=False, reden=str(err))
    log_activity(
        tenant=schedule.tenant,
        actor=actor_user,
        action="recurring_template_applied_to_order",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes={"verschil": {_label(k): v for k, v in verschil.items()}},
    )
    return KlaarstaandResultaat(order=order, datum=datum, toegepast=True)


def breng_regels_naar_stand(
    order: Order,
    schedule: OrderSchedule,
    oud: list[dict[str, Any]],
    nieuw: list[dict[str, Any]],
    datum: date,
    *,
    actor_user: Any | None,
    actor_type: str,
) -> dict[Sleutel, int]:
    """Zet het vaste deel van `order` per regel op de nieuwe stand; geeft het verschil terug.

    Contract: caller vergrendelt de order en draait dit in een savepoint. Eraf
    alleen van het vaste deel (extra's blijven), erbij met de deur-checks van een
    extra en de opties en tekst van de vaste regel. Weigeringen
    (`_terugval_fouten`) gaan naar de caller. Daarna de toeslag kleine bestelling
    opnieuw (`herreken_toeslag`). Telt de ordertotalen niet opnieuw.
    """
    # audit: geen gebruikersactie - helper; de aanroeper logt recurring_template_applied_to_order
    from orders.services.kleine_bestelling import herreken_toeslag
    from products.models import Product
    from recurring_orders.services.extra_lines import _ensure_product_leverbaar_op

    verschil = _verschil(oud, nieuw)
    stand = _stand(nieuw)
    bekend = set(_stand(oud)) | set(stand)
    naar_stand = {k: stand[k] - _vast_deel(order, k, bekend) for k in sorted(verschil)}
    for sleutel, delta in naar_stand.items():
        if delta < 0:
            _haal_vast_deel_af(order, sleutel, bekend, -delta, actor_user, actor_type)
    for sleutel, delta in naar_stand.items():
        if delta > 0:
            product = Product.objects.for_tenant(schedule.tenant).get(pk=sleutel[0])
            _ensure_product_leverbaar_op(schedule, product, datum)
            _regel_erbij(
                order,
                product,
                delta,
                actor_user,
                actor_type,
                option_ids=list(sleutel[1]),
                custom_text=sleutel[2] or None,
            )
    herreken_toeslag(order)
    return verschil


def verhuis_klaarstaande_naar(
    schedule: OrderSchedule, locatie: Any, *, actor_user: Any | None, actor_type: str
) -> KlaarstaandResultaat | None:
    """Zet de klaarstaande bestelling op het nieuwe afhaalpunt als hij nog aan te vullen is.

    Contract: zelfde voorwaarde en grendel als `pas_regels_toe_op_klaarstaande`;
    de verhuizing via `orders.services.order_edit.update_pickup_location` (tenant,
    cutoff, open op die dag, capaciteit). Is het nieuwe punt dicht op die dag, dan
    blijft de order op het oude punt en komt de reden terug; het nieuwe punt geldt
    vanaf de keer erna. Logt `recurring_template_location_applied_to_order`.
    """
    from core.services.activity_log import log_activity
    from orders.services.order_edit import update_pickup_location
    from recurring_orders.services.levering import eerstvolgende_levering

    levering = eerstvolgende_levering(schedule)
    if levering.doel is None or not levering.doel_aan_te_vullen:
        return None
    try:
        order = _vergrendel(schedule, levering.doel)
    except BestellingLigtVastError:
        return None
    datum = levering.doel_datum or levering.datum
    try:
        with transaction.atomic():
            verhuisd = update_pickup_location(
                order, locatie, schedule.tenant, actor_user=actor_user, actor_type=actor_type
            )
    except ValueError as err:
        # OrderEditNotAllowed (dicht) én CapacityError (een cap-laag vol op die dag) zijn
        # ValueErrors: de order blijft op het oude punt, de vaste verhuist wel (ronde 4).
        order.refresh_from_db()
        return KlaarstaandResultaat(order=order, datum=datum, toegepast=False, reden=str(err))
    if verhuisd:
        log_activity(
            tenant=schedule.tenant,
            actor=actor_user,
            action="recurring_template_location_applied_to_order",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"locatie_id": locatie.pk},
        )
    return KlaarstaandResultaat(order=order, datum=datum, toegepast=True)


def controleer_verwachte_bestelling(schedule: OrderSchedule, verwacht_order: str | None) -> None:
    """Weiger als de Wijzig-melding een andere klaarstaande bestelling noemde dan nu geldt.

    `verwacht_order`: het bestelnummer dat de melding boven Opslaan noemde ("geldt
    ook voor ..."), of leeg als de melding zei dat de wijziging pas de keer erna
    geldt. None = geen melding meegestuurd (backoffice): geen controle.
    Raises `LeveringVeranderdError` (409, er wordt niets opgeslagen).
    """
    from recurring_orders.services.levering import (
        VERANDERD_MELDING,
        LeveringVeranderdError,
        eerstvolgende_levering,
    )

    if verwacht_order is None:
        return
    levering = eerstvolgende_levering(schedule)
    nu = (
        levering.doel.order_number or ""
        if levering.doel is not None and levering.doel_aan_te_vullen
        else ""
    )
    if nu != verwacht_order:
        raise LeveringVeranderdError(gettext(VERANDERD_MELDING))


def wijzig_regels(
    schedule: OrderSchedule,
    nieuw: list[dict[str, Any]],
    *,
    actor_user: Any | None,
    actor_type: str,
    verwacht_order: str | None = None,
) -> KlaarstaandResultaat | None:
    """Wijzig de vaste regels en breng de klaarstaande bestelling mee (ingang voor de view).

    Eerst `controleer_verwachte_bestelling` (409, niets opgeslagen); dan de vaste
    regels (`update_template_lines`) en in dezelfde transactie de klaarstaande
    bestelling, met terugval als die het niet kan dragen.
    """
    from recurring_orders.services.template_edit import update_template_lines
    from recurring_orders.services.template_regels import regels_snapshot

    controleer_verwachte_bestelling(schedule, verwacht_order)
    template = schedule.template
    oud = regels_snapshot(template) if template is not None else []
    with transaction.atomic():
        update_template_lines(
            schedule=schedule,
            new_lines=nieuw,
            actor_user=actor_user,
            actor_type=actor_type,
            toepassen_op_klaarstaande=False,
        )
        # De stand na het opslaan, met de opties en tekst die de vaste regels hielden.
        na = regels_snapshot(template) if template is not None else []
        return pas_regels_toe_op_klaarstaande(
            schedule, oud, na, actor_user=actor_user, actor_type=actor_type
        )


def wijzig_locatie(
    schedule: OrderSchedule,
    locatie: Any,
    *,
    actor_user: Any | None,
    actor_type: str,
    verwacht_order: str | None = None,
) -> KlaarstaandResultaat | None:
    """Wijzig het afhaalpunt en verhuis de klaarstaande bestelling mee (ingang voor de view)."""
    from recurring_orders.services.template_edit import update_template_location

    controleer_verwachte_bestelling(schedule, verwacht_order)
    with transaction.atomic():
        update_template_location(
            schedule=schedule,
            new_location=locatie,
            actor_user=actor_user,
            actor_type=actor_type,
            toepassen_op_klaarstaande=False,
        )
        return verhuis_klaarstaande_naar(
            schedule, locatie, actor_user=actor_user, actor_type=actor_type
        )
