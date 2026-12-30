"""Eén wijzig-deadline voor de klant (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_03).

Eigen module zodat `order_edit.py` onder de size-backstop blijft (ADR-0007).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from django.utils import timezone

from orders.services.order_edit import OrderEditNotAllowed

if TYPE_CHECKING:
    from orders.models import Order


def ensure_klant_deadline(order: Order, now: datetime | None = None) -> None:
    """Weiger een klantwijziging na de wijzig-deadline van deze bestelling.

    Contract: de grens is `recurring_orders.services.levering.wijzigen_tot_voor`,
    de strengste van bakkerij- en klant-cutoff op de afhaal- of bezorgdag. Dat
    is dezelfde grens als Mijn herhalingen en het statuslabel tonen;
    `OrderEditService.can_edit` kent alleen de bakkerij-cutoff op `pickup_date` en
    slaat bezorgorders over. Alleen voor het klant-pad; balie en bakker houden hun
    eigen regels.

    Raises:
        OrderEditNotAllowed: de deadline is voorbij, met een zin voor de klant.
    """
    from recurring_orders.services.levering import wijzigen_tot_voor
    from shop.services.klant_status import moment_tekst

    tot = wijzigen_tot_voor(order)
    if tot is not None and (now or timezone.now()) >= tot:
        raise OrderEditNotAllowed(
            f"Deze bestelling ligt vast. Wijzigen kon tot {moment_tekst(tot)}."
        )
