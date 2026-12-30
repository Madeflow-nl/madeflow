"""Een open tafel annuleren zonder af te rekenen.

Aparte module omdat ``tafelplan.py`` tegen zijn bestandsbudget zit (ADR-0007),
net als ``tafel_samenvoegen.py`` en ``tafel_betalen.py``.

Waarom dit bestaat: een tafel die anders is aangeslagen (de verkoop ging toch via
de toonbank) bleef eeuwig open. Vrijgeven weigert een lopende bestelling en een
tafel zonder regels kan niet bestaan; afrekenen zou omzet boeken die er nooit was.
Zie ``docs/features/kassa-tafel-annuleren-en-schuifpaneel.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from kassa.models import Table
from kassa.services.tafelplan import (
    _TARGET_TYPE,
    TableError,
    _is_afrekenbaar,
    _lock_table,
    _status_in_zin,
    _weiger_bij_geld_onderweg,
)
from orders.models import Order
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.services_terminal import cancel_orphan_pos_payments

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant


def cancel_table(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    order_id: int,
    bedrag: Decimal,
    reden: str,
) -> Table:
    """Annuleer de lopende bestelling van een tafel en maak de tafel vrij.

    Waarheids-contract bij succes: de bestelling is ``cancelled`` met ``reden``,
    staat niet meer aan een open tafel, de tafel is vrij, en er staat een
    ``tafel_geannuleerd``-regel in het activiteitenlog. Er gaat geen mail uit en
    er is geen dagomzet-correctie nodig: een lopende tafel is ``not_paid`` en
    staat in geen ``DailyRevenue``.

    Weigert (``TableError``, fail-closed, niets gewijzigd) bij een lege reden, een
    vrije tafel, een andere bestelling dan ``order_id`` (de tafel is intussen
    afgerekend en opnieuw geopend), een ander bedrag dan ``bedrag`` (er is
    intussen bijbesteld of samengevoegd), een bestelling die niet meer open staat of
    niet naar geannuleerd mag, een deelbetaling, of een betaling die nog loopt.
    De rol (alleen eigenaar) bewaakt de view.
    """
    reden = (reden or "").strip()
    if not reden:
        raise TableError(gettext("Vul een reden in."))

    with transaction.atomic():
        table = _lock_table(tenant=tenant, table_id=table_id)
        order = _te_annuleren_bestelling(table, order_id, bedrag)
        totaal = order.total
        # Zelfde volgorde als OrderCancelService: eerst de reden op de order,
        # zodat hij in het orderdetail staat, dan de statusovergang.
        order.cancellation_reason = reden
        order.save(update_fields=["cancellation_reason", "updated_at"])
        try:
            OrderStatusService().transition(
                order,
                "cancelled",
                actor=actor,
                via="kassa",
                reason=reden,
                notify_customer=False,
            )
        except InvalidTransitionError as exc:
            # Bv. een tafelorder op ``failed`` na een mislukte betaling: die mag
            # niet naar geannuleerd. Een nette weigering, de atomic rolt de reden terug.
            raise TableError(
                gettext(
                    "De bestelling van %(naam)s kan niet geannuleerd worden "
                    "(status: %(status)s). Kijk in de backoffice."
                )
                % {"naam": table.naam, "status": _status_in_zin(order)}
            ) from exc
        # Zelfde vangnet als OrderCancelService: een opzijgezette pinpoging blijft
        # pending en zou anders als wees de dubbele-pin-grendel raken. Nooit paid.
        cancel_orphan_pos_payments(order)
        # tenant-unscoped: de order van deze tenant-gescoopte tafel
        Order.objects.filter(pk=order.pk).update(at_open_table=False)
        table.current_order = None
        table.last_order_at = None
        table.save(update_fields=["current_order", "last_order_at", "updated_at"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_geannuleerd",
            target_type=_TARGET_TYPE,
            target_id=table.pk,
            target_label=f"{table.naam} ({order.order_number}, EUR {totaal})",
            changes={"reden": reden, "bedrag": str(totaal), "order": order.order_number},
        )
    return table


def _te_annuleren_bestelling(table: Table, order_id: int, bedrag: Decimal) -> Order:
    """Het vangnet: elke reden om niet te annuleren, anders de bestelling zelf."""
    if table.current_order_id is None:
        raise TableError(gettext("%(naam)s is al vrij.") % {"naam": table.naam})
    # Ook de order op slot: bijbestellen (upsell) lockt alleen de order, niet de
    # tafel. Zonder deze lock kon een ronde die net bijkwam stil meevervallen.
    # tenant-unscoped: de order van deze tenant-gescoopte, gelockte tafel
    order: Order = Order.objects.select_for_update().get(pk=table.current_order_id)
    # Wat de eigenaar in het venster zag, moet precies zijn wat vervalt.
    if order.pk != order_id or order.outstanding_balance != bedrag:
        raise TableError(
            gettext("%(naam)s is intussen veranderd; open de tafel opnieuw.") % {"naam": table.naam}
        )
    if not _is_afrekenbaar(order):
        raise TableError(
            gettext("De bestelling van %(naam)s staat niet meer open; geef de tafel vrij.")
            % {"naam": table.naam}
        )
    if order.amount_paid > Decimal("0"):
        raise TableError(
            gettext("Er is al betaald aan %(naam)s; annuleren kan niet, reken de tafel af.")
            % {"naam": table.naam}
        )
    _weiger_bij_geld_onderweg(table=table, order=order)
    return order
