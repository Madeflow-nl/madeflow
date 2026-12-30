"""Zonder koppeling: de bakker meldt zelf dat een post-bestelling verzonden is.

Zie docs/features/verzendkoppeling.md, "Zonder koppeling". Met een koppeling meldt PostNL dit
bij de eerste scan (webhook); zonder koppeling zou de bestelling anders nooit op onderweg
komen en kreeg de klant nooit de onderweg-mail. De statusovergang stuurt die mail.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from core.services.activity_log import log_activity


class VerzondenGeweigerd(ValueError):
    """Deze bestelling kan niet zelf als verzonden gemeld worden; reden voor de bakker."""


def verzonden_weigerreden(tenant: Any, order: Any) -> str | None:
    """Waarom de bakker dit niet zelf kan melden, of ``None``. Fail-closed."""
    from integrations.models import Zending
    from integrations.services.vervoerder_koppeling import actieve_koppeling

    nummer = order.order_number or order.pk
    if order.tenant_id != tenant.pk:
        return gettext("Deze bestelling hoort niet bij jouw bakkerij.")
    if not order.shipping_method:
        return gettext("Bestelling %(nummer)s gaat niet per post.") % {"nummer": nummer}
    if order.status != "processing":
        return gettext("Bestelling %(nummer)s kan nu niet als verzonden gemeld worden.") % {
            "nummer": nummer
        }
    if actieve_koppeling(tenant) is not None:
        return gettext("Met een gekoppelde vervoerder meldt PostNL dit zelf bij de eerste scan.")
    if (
        Zending.objects.for_tenant(tenant)
        .filter(order=order, richting="heen", status__in=("onderweg", "bezorgd"))
        .exists()
    ):
        return gettext("Bestelling %(nummer)s is al onderweg volgens de vervoerder.") % {
            "nummer": nummer
        }
    from orders.services.herroeping import herroeping_weigerreden

    return herroeping_weigerreden(order)


def markeer_verzonden(
    *, tenant: Any, order: Any, actor: Any, track_trace_code: str = "", request: Any = None
) -> None:
    """Zet de bestelling op onderweg (onderweg-mail gaat mee) met een optionele T&T-code.

    Raises:
        VerzondenGeweigerd: zie ``verzonden_weigerreden``.
    """
    from django.db import transaction

    from orders.models import Order
    from orders.services.order_status import OrderStatusService

    with transaction.atomic():
        # Lock zoals het vastleggen van een herroeping: die twee mogen elkaar niet kruisen.
        Order.objects.for_tenant(tenant).select_for_update().filter(pk=order.pk).first()
        reden = verzonden_weigerreden(tenant, order)
        if reden:
            raise VerzondenGeweigerd(reden)
        if track_trace_code:
            order.track_trace_code = track_trace_code
            order.save(update_fields=["track_trace_code", "updated_at"])
        OrderStatusService().transition(
            order, "ready_shipping", actor=actor, via="handmatig", reason="Zelf verzonden gemeld"
        )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="order_verzonden",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or str(order.pk),
        changes={"track_trace_code": {"new": track_trace_code}} if track_trace_code else None,
        request=request,
    )


def bezorgd_weigerreden(tenant: Any, order: Any) -> str | None:
    """Waarom de bakker dit niet zelf als bezorgd kan melden, of ``None``. Fail-closed."""
    from integrations.services.vervoerder_koppeling import actieve_koppeling

    nummer = order.order_number or order.pk
    if order.tenant_id != tenant.pk:
        return gettext("Deze bestelling hoort niet bij jouw bakkerij.")
    if not order.shipping_method or order.status != "ready_shipping":
        return gettext("Bestelling %(nummer)s is nog niet onderweg.") % {"nummer": nummer}
    if actieve_koppeling(tenant) is not None:
        return gettext("Met een gekoppelde vervoerder meldt PostNL de bezorging zelf.")
    return None


def markeer_bezorgd(*, tenant: Any, order: Any, actor: Any, request: Any = None) -> None:
    """Zonder koppeling: de bakker rondt een verzonden post-bestelling zelf af.

    Raises:
        VerzondenGeweigerd: zie ``bezorgd_weigerreden``.
    """
    from orders.services.order_status import OrderStatusService

    reden = bezorgd_weigerreden(tenant, order)
    if reden:
        raise VerzondenGeweigerd(reden)
    OrderStatusService().transition(
        order, "completed", actor=actor, via="handmatig", reason="Zelf bezorgd gemeld"
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="order_bezorgd",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or str(order.pk),
        request=request,
    )
