"""Twee lopende tafels samenvoegen tot een rekening.

Aparte module omdat ``tafelplan.py`` al tegen zijn bestandsbudget aan zit
(ADR-0007) en samenvoegen een eigen, scherp afgebakend contract heeft.

Waarom niet via ``add_lines_to_table``: dat pad prijst opnieuw uit de catalogus.
De gast heeft al besteld tegen de prijs die op zijn regel staat, dus de regels
verhuizen hier ongewijzigd mee, met hun btw-snapshot, opties en vrije-regel-
gegevens.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from kassa.models import Table
from kassa.services.tafel_betalen import lopende_betaling_naam
from kassa.services.tafelplan import (
    _TARGET_TYPE,
    TableError,
    _is_afrekenbaar,
    _lock_table,
    _lock_table_lezend,
)
from orders.models import Order, OrderLine
from orders.services.order_status import OrderStatusService

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant


def merge_tables(*, tenant: Tenant, actor: User, van_id: int, naar_id: int) -> Table:
    """Schuif de rekening van tafel ``van`` bij die van tafel ``naar``.

    Waarheids-contract bij succes: alle regels van de bronbestelling staan
    ongewijzigd op de doelbestelling, het totaal van de doeltafel is de som van
    beide, de bronbestelling is ``cancelled`` met reden en zonder regels, de
    bron-tafel is vrij en de doeltafel loopt door. Niet terug te draaien.

    Weigert (``TableError``, fail-closed, niets gewijzigd) bij: dezelfde tafel,
    een vrije bron, een vrije doeltafel (dat is verhuizen), een bestelling die
    niet meer open staat, een deelbetaling op een van beide, of een betaling die
    op een van beide nog loopt. Dat laatste is
    geen kieskeurigheid: de dagomzet verdeelt per bestelling en niet per
    betaling, dus een al betaald deel zou bij de verkeerde bestelling landen.

    Er is bewust geen dagomzet-correctie nodig: aan een lopende tafel hangt een
    ``not_paid``-order, die staat niet in een ``DailyRevenue``. De annulering
    onderdrukt de klantmail: samenvoegen is een handeling van de bediening, geen
    bericht aan de gast.
    """
    if van_id == naar_id:
        raise TableError(gettext("Dat is dezelfde tafel."))

    with transaction.atomic():
        # Altijd in dezelfde volgorde vergrendelen, net als move_table: anders
        # kunnen twee kassa's die elkaars tafels samenvoegen blijven wachten.
        eerst, tweede = sorted((van_id, naar_id))
        _lock_table(tenant=tenant, table_id=eerst)
        _lock_table(tenant=tenant, table_id=tweede)
        van = _lock_table_lezend(tenant=tenant, table_id=van_id)
        naar = _lock_table_lezend(tenant=tenant, table_id=naar_id)

        order_van, order_naar = _te_voegen_bestellingen(van=van, naar=naar)

        # tenant-unscoped: de regels van een order die aan deze tenant-gescoopte
        # tafel hangt. Bewust een bulk-update: de prijzen en btw-snapshots gaan
        # ongewijzigd mee naar de andere bestelling.
        OrderLine.objects.filter(order=order_van).update(order=order_naar)
        order_van.recalculate_totals()
        order_naar.recalculate_totals()

        OrderStatusService().transition(
            order_van,
            "cancelled",
            via="system",
            reason=f"Samengevoegd met {naar.naam}",
            notify_customer=False,
        )
        # tenant-unscoped: eigen order, hierboven al tenant-gescoopt opgehaald
        Order.objects.filter(pk=order_van.pk).update(at_open_table=False)

        van.current_order = None
        van.last_order_at = None
        van.save(update_fields=["current_order", "last_order_at", "updated_at"])
        naar.last_order_at = timezone.now()
        naar.save(update_fields=["last_order_at", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=actor,
            action="tafel_samengevoegd",
            target_type=_TARGET_TYPE,
            target_id=naar.pk,
            target_label=(
                f"{van.naam} bij {naar.naam} ({order_naar.order_number}, EUR {order_naar.total})"
            ),
        )
    return naar


def _te_voegen_bestellingen(*, van: Table, naar: Table) -> tuple[Order, Order]:
    """Het vangnet van ``merge_tables``: elke reden om niet samen te voegen.

    Geeft de twee bestellingen terug als het wel mag, zodat de aanroeper geen
    tweede keer op ``None`` hoeft te controleren.
    """
    order_van = van.current_order
    order_naar = naar.current_order
    if order_van is None:
        raise TableError(
            gettext("%(naam)s is vrij; er is niets samen te voegen.") % {"naam": van.naam}
        )
    if order_naar is None:
        raise TableError(
            gettext("%(naam)s is vrij; verhuis de tafel in plaats van samen te voegen.")
            % {"naam": naar.naam}
        )
    if not _is_afrekenbaar(order_van):
        raise TableError(
            gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": van.naam}
        )
    if not _is_afrekenbaar(order_naar):
        raise TableError(
            gettext("De bestelling van %(naam)s staat niet meer open.") % {"naam": naar.naam}
        )
    for tafel, order in ((van, order_van), (naar, order_naar)):
        if order.amount_paid > Decimal("0"):
            raise TableError(
                gettext("Er is al betaald aan %(naam)s; die rekening kan niet samengevoegd worden.")
                % {"naam": tafel.naam}
            )
        # Ook een betaling die nog LOOPT is een bezwaar. De annulering van de
        # bronbestelling ruimt geen betalingen op (die route doet alleen mail en
        # de dagomzet-correctie), dus een openstaande QR zou blijven leven op een
        # order die daarna op nul staat. Betaalt de gast hem alsnog, dan landt
        # het geld op een geannuleerde EUR 0-order terwijl de doeltafel het volle
        # bedrag nog open heeft.
        naam = lopende_betaling_naam(order)
        if naam is not None:
            raise TableError(
                gettext(
                    "Er loopt een %(betaling)s op %(naam)s; breek die eerst af of reken hem af."
                )
                % {"betaling": naam, "naam": tafel.naam}
            )
    return order_van, order_naar
