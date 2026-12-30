"""Afhaalpunt en regels samen naar de klaarstaande bestelling (koude blik 3 okt 2026).

`wijzig_vaste_bestelling` wijzigt eerst de vaste afspraak en zet de wijziging daarna
in één keer op de bestelling die al klaarstond toen de bakker of klant de melding
zag ("geldt ook voor ..."). Alles of niets per bestelling: kon hij het afhaalpunt
niet dragen maar de regels wel (of andersom), dan klopte de mail niet meer
(bevinding 2). En de bestelling ligt vast vóór het ritme verandert, anders viel hij
na een ritmewissel buiten het venster van de eerstvolgende levering (bevinding 4).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext as _

from recurring_orders.services.levering_wijzig import (
    KlaarstaandResultaat,
    _label,
    _terugval_fouten,
    breng_regels_naar_stand,
)

if TYPE_CHECKING:
    from orders.models import Order, PickupLocation
    from recurring_orders.models import OrderSchedule


def pas_wijziging_toe_op_klaarstaande(
    schedule: OrderSchedule,
    doel: Order | None,
    *,
    locatie: PickupLocation | None,
    oud: list[dict[str, Any]] | None,
    nieuw: list[dict[str, Any]] | None,
    actor_user: Any | None,
    actor_type: str,
) -> KlaarstaandResultaat | None:
    """Zet nieuw afhaalpunt en nieuwe regels in één savepoint op `doel`.

    Contract:
        - `doel`: de klaarstaande bestelling die nog aan te vullen was toen de
          wijziging begon (None = er stond niets klaar: None terug).
        - Onder de grendel opnieuw getoetst (`_vergrendel`); ligt hij intussen
          vast, dan None: de wijziging geldt vanaf de keer erna.
        - Kan de bestelling één van beide niet dragen (dag dicht, capaciteit,
          leverbaarheid), dan rolt het savepoint alles op de bestelling terug en
          komt `toegepast=False` met de reden terug; de vaste afspraak blijft
          gewijzigd (besluit koude blik ronde 3).
        - Logt `recurring_template_applied_to_order` en/of
          `recurring_template_location_applied_to_order` als hij is toegepast.
    """
    from core.services.activity_log import log_activity
    from orders.services.order_edit import update_pickup_location
    from recurring_orders.services.extra_in_order import BestellingLigtVastError, _vergrendel

    regels = oud is not None and nieuw is not None and oud != nieuw
    if doel is None or (locatie is None and not regels):
        return None
    try:
        order = _vergrendel(schedule, doel)
    except BestellingLigtVastError:
        return None
    datum: date = order.fulfilment_date or schedule.next_run_date
    verschil: dict[Any, int] = {}
    verhuisd = False
    # Dicht of vol op die dag (OrderEditNotAllowed, CapacityError) zijn ValueErrors.
    terugval: tuple[type[Exception], ...] = (ValueError, *_terugval_fouten())
    try:
        with transaction.atomic():
            if locatie is not None:
                try:
                    verhuisd = update_pickup_location(
                        order,
                        locatie,
                        schedule.tenant,
                        actor_user=actor_user,
                        actor_type=actor_type,
                    )
                except ValueError as err:
                    # De orderpad-tekst ("Kies eerst een andere datum...") past hier niet:
                    # de bakker kiest geen datum voor deze bestelling (E2E 3 okt).
                    raise ValueError(_punt_kan_niet(locatie, datum)) from err
            if regels:
                assert oud is not None and nieuw is not None
                verschil = breng_regels_naar_stand(
                    order, schedule, oud, nieuw, datum, actor_user=actor_user, actor_type=actor_type
                )
                order.recalculate_totals()
    except terugval as err:
        order.refresh_from_db()
        return KlaarstaandResultaat(order=order, datum=datum, toegepast=False, reden=str(err))
    if verhuisd and locatie is not None:
        log_activity(
            tenant=schedule.tenant,
            actor=actor_user,
            action="recurring_template_location_applied_to_order",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"locatie_id": locatie.pk},
        )
    if verschil:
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


def _punt_kan_niet(locatie: PickupLocation, datum: date) -> str:
    """Leesbare reden waarom de klaarstaande bestelling niet naar het nieuwe punt kan.

    Hele zin in de taal van het verzoek (61T010); de locatienaam blijft letterlijk.
    """
    from recurring_orders.services.levering_preview import dag_datum_taal

    return _("%(locatie)s is op %(datum)s dicht of vol") % {
        "locatie": locatie.name,
        "datum": dag_datum_taal(datum),
    }
