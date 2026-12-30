"""Statusupdates van de vervoerder verwerken (docs/features/verzendkoppeling.md).

Waarheids-contract:
- De zending gaat alleen vooruit (``status_rang``); dubbele of late updates doen niets.
- Label gemaakt verandert de order niet (besluit 3a). De eerste scan (``onderweg``)
  zet de track & trace op de order en daarna de order op ``ready_shipping``; de
  bestaande mail ``order_shipped`` gaat dan één keer uit. ``bezorgd`` zet de order
  op ``completed``.
- Een retour-zending of een order die al klaar, geannuleerd of terugbetaald is: alleen
  de zending bijwerken, de order niet aanraken.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.logging import get_logger
from integrations.models import VervoerderKoppeling, Zending
from integrations.vervoerders.base import BEZORGD, ONDERWEG, status_rang
from integrations.vervoerders.registry import adapter_voor

logger = get_logger(__name__)

VERVOERDER_WEBHOOK_PREFIX = "/webhooks/vervoerder/"


def webhook_url_voor(koppeling: VervoerderKoppeling) -> str:
    """Absolute webhook-URL op ``settings.WEBHOOK_HOST`` met ``publiek_id`` en token."""
    return (
        f"https://{settings.WEBHOOK_HOST}{VERVOERDER_WEBHOOK_PREFIX}"
        f"{koppeling.publiek_id}/{koppeling.webhook_token}/"
    )


def _volg_order(zending: Zending, nieuw: str) -> None:
    """Order volgt de zending: eerste scan -> onderweg (mail), bezorgd -> voltooid."""
    from orders.services.order_status import OrderStatusService

    order = zending.order
    if status_rang(nieuw) >= status_rang(ONDERWEG) and not order.track_trace_code:
        order.track_trace_code = zending.barcode
        order.track_trace_url = zending.track_url
        order.save(update_fields=["track_trace_code", "track_trace_url", "updated_at"])
    service = OrderStatusService()
    if nieuw == ONDERWEG and order.status == "processing":
        service.transition(order, "ready_shipping", via="webhook", reason="Eerste scan PostNL")
    elif nieuw == BEZORGD and order.status in ("processing", "ready_shipping"):
        # Ook vanuit processing (eerste scan gemist): direct voltooid, geen "onderweg"-mail achteraf.
        service.transition(order, "completed", via="webhook", reason="Bezorgd volgens PostNL")


def verwerk_zendinggebeurtenis(
    *, tenant_id: int, koppeling_id: int, gebeurtenis: Mapping[str, Any]
) -> None:
    """Verwerk één hook; onbekend of ouder dan de huidige status = niets."""
    # audit: geen gebruikersactie - webhook van de vervoerder; de transitie logt zelf
    extern_id = str(gebeurtenis.get("shipment_id", ""))
    with transaction.atomic():
        zending = (
            Zending.objects.select_for_update()
            .select_related("order", "koppeling")
            .filter(tenant_id=tenant_id, koppeling_id=koppeling_id, extern_id=extern_id)
            .exclude(extern_id="")
            .first()
        )
        if zending is None:
            logger.warning("vervoerder_webhook_onbekende_zending", extra={"extern_id": extern_id})
            return
        vertaling = adapter_voor(zending.koppeling).vertaal_status(
            gebeurtenis, zending.order.shipping_postcode or ""
        )
        if vertaling is None or status_rang(vertaling.status) <= status_rang(zending.status):
            return
        zending.status = vertaling.status
        zending.barcode = vertaling.barcode or zending.barcode
        zending.track_url = vertaling.track_url or zending.track_url
        zending.laatste_status_at = timezone.now()
        zending.save(
            update_fields=["status", "barcode", "track_url", "laatste_status_at", "updated_at"]
        )
        if zending.richting == "heen":
            _volg_order(zending, vertaling.status)
