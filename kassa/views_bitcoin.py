"""HTTP-laag voor een bitcoin-toonbankbetaling (kassa, Lightning).

Alleen binding, validatie en foutvertaling; de business-kern zit in
``kassa.services.bitcoin_sale``. Eigen module naast ``views_pin_terminal.py``,
zodat elk betaalpad zijn eigen bestand houdt.

Status en annuleren hebben hier bewust GEEN eigen endpoint: ``qr_status`` en
``qr_cancel`` zijn methode-neutraal (ze kijken naar de order en naar betaalde
payments) en worden hergebruikt. Eén pad, geen tweede waarheid.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers import BitcoinStartSerializer, PickupBitcoinStartSerializer
from kassa.serializers_korting import kassa_korting_uit
from kassa.services.bitcoin_sale import start_bitcoin_for_pickup, start_bitcoin_sale
from orders.services.losse_bon import losse_bon_of_none
from pricing.services import bitcoin_configured, bitcoin_inbound_room_eur

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def bitcoin_start(request: HttpRequest) -> JsonResponse:
    """Start een bitcoin-betaling: maak de order + invoice, geef de QR terug.

    De order wordt hier NIET op betaald gezet; dat doet de BTCPay-webhook
    (fail-closed). De UI toont de Lightning-code als QR en pollt `qr_status`.

    De gate is ``bitcoin_configured``, de pure databasecheck, bewust niet
    ``bitcoin_gate_open``: die pingt de node en dat hoort niet in een pad waar
    een kassier op staat te wachten. Ligt de node plat, dan blijkt dat hieronder
    uit de invoice-call en krijgt de kassier een nette 502.

    De redirect-URL wijst naar de bedankpagina van de kassa. Bij een scan met een
    wallet komt de klant daar nooit; hij telt alleen als de betaling toch via de
    BTCPay-pagina zou lopen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    if not bitcoin_configured(tenant):
        return JsonResponse(
            {"detail": gettext("Bitcoin staat niet aan voor deze bakkerij.")}, status=400
        )

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = BitcoinStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    room = bitcoin_inbound_room_eur(tenant)
    if room is not None and room <= 0:
        # Kanaal vol: de klant zou de QR scannen en de betaling zien stranden.
        # Liever nu weigeren met een leesbare melding (bewuste keuze: de knop
        # blijft staan, hij doet alleen niets).
        return JsonResponse(
            {"detail": gettext("Bitcoin kan nu niet, de ruimte is op. Kies pin of contant.")},
            status=409,
        )

    try:
        losse_bon = losse_bon_of_none(tenant, data.get("extra_bij_order_id"))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    try:
        result = start_bitcoin_sale(
            tenant=tenant,
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            redirect_url=request.build_absolute_uri("/betaald/"),
            receipt_email=data.get("receipt_email", ""),
            losse_bon=losse_bon,
            korting=kassa_korting_uit(data.get("korting")),
            actor=request.user if request.user.is_authenticated else None,
        )
    except ValueError as exc:
        # bv. product van andere tenant, lege regels, vrij bedrag boven plafond, korting
        return JsonResponse({"detail": str(exc)}, status=400)
    except Exception:
        logger.exception("kassa_bitcoin_start_failed")
        return JsonResponse(
            {"detail": gettext("Bitcoin-betaling kon niet gestart worden. Probeer opnieuw.")},
            status=502,
        )

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "payment_link": result.payment_link,
            "qr_data_uri": result.qr_data_uri,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_bitcoin_start(request: HttpRequest) -> JsonResponse:
    """Afhaal-modus: start een bitcoin-betaling tegen een bestaande afhaal-order.

    Rekent het OPENSTAANDE saldo af, niet het ordertotaal: een deels
    vooruitbetaalde klant mag aan de balie alleen het verschil betalen. De order
    wordt hier NIET op betaald/afgehaald gezet; dat doet de BTCPay-webhook via de
    ``kassa_settle_on_payment``-marker (fail-closed). De UI pollt `qr_status` tot
    de order op `completed` staat en breekt af via `pickup_qr_cancel`, dat
    methode-neutraal is.
    """
    from kassa.services.pickup import PickupSettleError

    tenant = request.tenant  # type: ignore[attr-defined]

    if not bitcoin_configured(tenant):
        return JsonResponse(
            {"detail": gettext("Bitcoin staat niet aan voor deze bakkerij.")}, status=400
        )

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PickupBitcoinStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    room = bitcoin_inbound_room_eur(tenant)
    if room is not None and room <= 0:
        return JsonResponse(
            {"detail": gettext("Bitcoin kan nu niet, de ruimte is op. Kies pin of contant.")},
            status=409,
        )

    try:
        result = start_bitcoin_for_pickup(
            tenant=tenant,
            order_id=data["order_id"],
            redirect_url=request.build_absolute_uri("/betaald/"),
            receipt_email=data.get("receipt_email", ""),
            expected_total=data.get("expected_total"),
            amount=data.get("amount"),
        )
    except PickupSettleError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except Exception:
        logger.exception("kassa_pickup_bitcoin_start_failed")
        return JsonResponse(
            {"detail": gettext("Bitcoin-betaling kon niet gestart worden. Probeer opnieuw.")},
            status=502,
        )

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "payment_link": result.payment_link,
            "qr_data_uri": result.qr_data_uri,
            "outstanding": str(result.order.outstanding_balance),
        }
    )
