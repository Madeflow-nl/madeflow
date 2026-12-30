"""Kassamelding voor reserveer direct: betaalde of teruggestorte reserveringen.

De kassa vraagt dit elke 15 seconden op en toont elke ongeziene melding over het
hele scherm tot een medewerker 'Gezien' tikt. Alleen reserveringen voor vandaag;
klantgegevens alleen hier, achter de kassalogin. Zie
``docs/features/reserveer-direct.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.services.winkel_open import winkel_status
from production.models import OnlineReservering, ReserveringUitkomst

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant

SOORT = {ReserveringUitkomst.BETAALD: "betaald", ReserveringUitkomst.TERUGBETAALD: "op"}


class MeldingNietGevonden(Exception):
    """Geen melding met dit id bij deze bakkerij."""


def kassa_meldingen(tenant: Tenant) -> list[dict[str, Any]]:
    """Ongeziene betaalde of teruggestorte reserveringen van vandaag, oudste eerst."""
    # audit: geen gebruikersactie - readonly poll van de kassa
    reserveringen = (
        OnlineReservering.objects.filter(
            tenant=tenant,
            kassa_gezien_op__isnull=True,
            uitkomst__in=list(SOORT),
            order__pickup_date=timezone.localdate(),
        )
        .select_related("order__customer")
        .prefetch_related("order__lines__product")
        .order_by("aangemaakt_op")
    )
    status = winkel_status(tenant)
    sluit_om = status.sluit_om.strftime("%H:%M") if status.sluit_om else None
    return [_melding(reservering, sluit_om) for reservering in reserveringen]


def _melding(reservering: OnlineReservering, sluit_om: str | None) -> dict[str, Any]:
    order = reservering.order
    klant = order.customer
    return {
        "id": reservering.pk,
        "soort": SOORT[ReserveringUitkomst(reservering.uitkomst)],
        # Wat de klant bij het reserveren typte (op de order), anders het klantrecord.
        "naam": order.billing_name or (klant.name if klant else ""),
        "telefoon": order.billing_phone or (klant.phone if klant else ""),
        "regels": [
            {"aantal": regel.quantity, "naam": regel.product.name if regel.product else ""}
            for regel in order.lines.all()
        ],
        "bedrag": str(order.total),
        "ophalen_voor": sluit_om,
        "ordernummer": order.order_number,
    }


@transaction.atomic
def markeer_gezien(
    tenant: Tenant, reservering_id: int, actor: AbstractBaseUser | AnonymousUser | None
) -> OnlineReservering:
    """Zet een melding op gezien (idempotent); een tweede keer verandert niets."""
    reservering: OnlineReservering | None = (
        OnlineReservering.objects.select_for_update()
        .filter(tenant=tenant, pk=reservering_id)
        .select_related("order")
        .first()
    )
    if reservering is None:
        raise MeldingNietGevonden
    if reservering.kassa_gezien_op is None:
        reservering.kassa_gezien_op = timezone.now()
        reservering.kassa_gezien_door_id = getattr(actor, "pk", None)
        reservering.save(update_fields=["kassa_gezien_op", "kassa_gezien_door"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="reserveer_direct_gezien",
            target_type="order",
            target_id=reservering.order_id,
            target_label=reservering.order.order_number or "",
        )
    return reservering
