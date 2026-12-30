"""Kassa-pinterminal-views (mollie-pinterminal).

COMMIT_6: ``set_device_terminal`` — elk iPad (``KassaTrustedDevice``) onthoudt welke
pinterminal het aanstuurt. COMMIT_8 breidt deze module uit met
``pin_start``/``pin_status``/``pin_cancel``. Gating spiegelt de QR-endpoints
(``kassa/views.py``): ingelogd + cashier-rol + POST-only; input via DRF-serializer.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from kassa.serializers import (
    DeviceTerminalSerializer,
    PickupPinStartSerializer,
    PinTerminalStartSerializer,
    QrOrderRefSerializer,
)
from kassa.serializers_korting import kassa_korting_uit
from kassa.services.checkout import qr_sale_state
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, get_active_device
from kassa.services.kassa_korting import KortingError
from kassa.services.pickup import (
    PickupSettleError,
    cancel_pin_for_pickup,
    start_pin_for_pickup,
)
from kassa.services.pin_sale import PinSaleError, cancel_pin_sale, start_pin_sale
from orders.models import Order
from orders.services.losse_bon import losse_bon_of_none
from payments.models import HAS_PROVIDER_REFERENCE_Q, Payment
from payments.pin_receipts import pin_questions, receipt_for_payment
from payments.services_ccv_softpos import link_for
from payments.services_terminal import POS_METHOD, PosPaymentError
from payments.services_terminal_intent import pos_attempt_unresolved
from payments.terminal_providers import reference_of, refresh_pos_payment
from promotions.services.redemption import PromoError

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def set_device_terminal(request: HttpRequest) -> JsonResponse:
    """Sla op welke pinterminal dít vertrouwde toestel aanstuurt.

    Het toestel wordt uit de device-cookie geresolved (``get_active_device``);
    geen actief toestel → 400 (geen anonieme keuze). De terminal-tenant-binding is
    de buitendeur (``DeviceTerminalSerializer``); ``terminal: null`` wist de keuze.
    ``log_activity`` bij elke wijziging.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    device = get_active_device(tenant, token) if token else None
    if device is None:
        return JsonResponse({"detail": gettext("Geen vertrouwd toestel.")}, status=400)

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = DeviceTerminalSerializer(data=payload, context={"request": request})
    if not serializer.is_valid():
        return JsonResponse(
            {"detail": gettext("Ongeldige invoer."), "errors": serializer.errors}, status=400
        )

    terminal = serializer.validated_data["terminal"]  # MollieTerminal | None
    device.selected_terminal = terminal
    device.save(update_fields=["selected_terminal"])
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="kassa_terminal_gekozen",
        target_type="kassa_trusted_device",
        target_id=device.pk,
        target_label=device.label or str(device),
        changes={"terminal_id": terminal.mollie_terminal_id if terminal else None},
        request=request,
    )
    return JsonResponse({"ok": True, "terminal": terminal.pk if terminal else None})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pin_start(request: HttpRequest) -> JsonResponse:
    """Start een pinbetaling: bouw de order + activeer de gekozen terminal.

    Spiegelt ``qr_start``. De order wordt NIET hier op betaald gezet (dat doet de
    webhook, fail-closed); de UI pollt ``pin_status``. De terminal hangt aan dit
    toestel (``selected_terminal``, COMMIT_6) - niet uit de payload vertrouwd.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    device = get_active_device(tenant, token) if token else None
    if device is None:
        return JsonResponse({"detail": gettext("Geen vertrouwd toestel.")}, status=400)

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PinTerminalStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        losse_bon = losse_bon_of_none(tenant, data.get("extra_bij_order_id"))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    webhook_url = request.build_absolute_uri("/api/payments/webhook/")
    try:
        result = start_pin_sale(
            tenant=tenant,
            device=device,
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            webhook_url=webhook_url,
            receipt_email=data.get("receipt_email", ""),
            actor=request.user,
            losse_bon=losse_bon,
            korting=kassa_korting_uit(data.get("korting")),
        )
    except (KortingError, PromoError) as exc:
        # Geweigerde korting of actiecode: nette melding, de verkoop rolde terug.
        return JsonResponse({"detail": str(exc)}, status=400)
    except PinSaleError as exc:
        # Nette correctie-melding (geen terminal gekozen) -> 400, geen 502.
        return JsonResponse({"detail": str(exc)}, status=400)
    except PosPaymentError as exc:
        # Correctie-melding vanuit create_pos_payment (terminal heeft nog een open
        # pinopdracht) -> 400 met de nette tekst, geen generieke 502. ``same_attempt``
        # zegt de kassa of "Opnieuw" dezelfde sleutel moet sturen (uitkomst onbekend).
        same = pos_attempt_unresolved(tenant, str(data["idempotency_key"]))
        return JsonResponse({"detail": str(exc), "same_attempt": same}, status=400)
    except Exception:
        # Mollie-/config-fout: order NOOIT betaald, terminal-fout terug als 502.
        logger.exception("kassa_pin_start_failed")
        return JsonResponse(
            {
                "detail": gettext("De pinterminal kon niet worden gestart. Probeer opnieuw."),
                "same_attempt": pos_attempt_unresolved(tenant, str(data["idempotency_key"])),
            },
            status=502,
        )

    order = result.order
    terminal = device.selected_terminal  # gegarandeerd gezet (start_pin_sale weigert anders)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="kassa_pinbetaling_gestart",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or str(order.pk),
        changes={"terminal_id": terminal.mollie_terminal_id if terminal else None},
        request=request,
    )
    antwoord: dict[str, object] = {"order_id": order.pk}
    # Tap to Pay (C17): de browser opent de CCV SoftPOS-app; de uitkomst leest hij daarna
    # gewoon via pin_status, nooit uit de terugkeer van de app.
    link = link_for(order.payments.filter(method=POS_METHOD).order_by("-pk").first())
    if link:
        antwoord["softpos_url"] = link
    return JsonResponse(antwoord)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_pin_start(request: HttpRequest) -> JsonResponse:
    """Reken een bestaande afhaal-order af op de pinterminal (saldo).

    Het pin-zusje van ``pickup_qr_start``: activeert de gekozen terminal voor het
    OPENSTAAND SALDO en zet de ``kassa_settle_on_payment``-marker. De order wordt
    NIET hier op betaald/afgehaald gezet (dat doet de webhook, fail-closed); de UI
    pollt ``pin_status`` op ``order_id``. De terminal hangt aan dit toestel
    (``selected_terminal``) - niet uit de payload vertrouwd. Het ``log_activity``
    zit in ``start_pin_for_pickup`` (de service), niet hier.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    device = get_active_device(tenant, token) if token else None
    if device is None:
        return JsonResponse({"detail": gettext("Geen vertrouwd toestel.")}, status=400)

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PickupPinStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    webhook_url = request.build_absolute_uri("/api/payments/webhook/")
    try:
        result = start_pin_for_pickup(
            tenant=tenant,
            order_id=data["order_id"],
            device=device,
            webhook_url=webhook_url,
            idempotency_key=data["idempotency_key"],
            receipt_email=data.get("receipt_email", ""),
            expected_total=data.get("expected_total"),
            amount=data.get("amount"),
        )
    except PickupSettleError as exc:
        # Al betaald/afgerond, saldo <= 0 of gewijzigd totaal -> nette 409.
        return JsonResponse({"detail": str(exc)}, status=409)
    except PosPaymentError as exc:
        # Geen gekozen terminal (correctie-melding) -> 400, geen 502.
        return JsonResponse({"detail": str(exc)}, status=400)
    except Exception:
        # Geen eigen key / Mollie-fout: order NOOIT betaald, terminal-fout -> 502.
        logger.exception("kassa_pickup_pin_start_failed")
        return JsonResponse(
            {"detail": gettext("De pinterminal kon niet worden gestart. Probeer opnieuw.")},
            status=502,
        )

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "amount": str(result.amount),
            "terminal_label": result.terminal_label,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def pin_status(request: HttpRequest) -> JsonResponse:
    """Status-poll voor de pin-UI; verifieert open POS-status bij Mollie.

    POS-terminals kunnen hun eigen time-out eerder/later afronden dan onze UI.
    Daarom lezen we bij een open POS-payment actief de Mollie-status in plaats
    van blind op de webhook te wachten. Zo hoeft de browser bij time-out niet
    automatisch te cancellen, wat echte terminals in een foutstaat kan duwen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    query = QrOrderRefSerializer(data=request.GET)
    if not query.is_valid():
        return JsonResponse({"detail": query.errors}, status=400)

    order = Order.objects.for_tenant(tenant).filter(pk=query.validated_data["order_id"]).first()
    if order is None:
        return JsonResponse({"detail": gettext("Onbekende order.")}, status=404)

    pending_pos = (
        order.payments.filter(HAS_PROVIDER_REFERENCE_Q, method=POS_METHOD, status="pending")
        .order_by("-created_at")
        .first()
    )
    if pending_pos is not None and reference_of(pending_pos):
        try:
            refresh_pos_payment(tenant, pending_pos)
            order.refresh_from_db()
        except Exception:
            logger.exception("kassa_pin_status_refresh_failed", order_id=order.pk)

    return JsonResponse(
        {
            "state": qr_sale_state(order),
            "order_number": order.order_number or "",
            **_pin_feedback(tenant, pending_pos),
        }
    )


def _pin_feedback(tenant: Tenant, payment: Payment | None) -> dict[str, object]:
    """Wat de terminal de kassier wil laten weten: de laatste melding en eventuele vragen.

    Additief op het antwoord van de statuscheck. Een aanbieder zonder neutraal kenmerk
    (Mollie) heeft geen melding en geen bonnen: dan zijn de velden leeg, zonder query.
    Bij een aanbieder met bonnen kost dit één lezing: staat de bon er, dan is de uitkomst
    bekend en gaan de vragen mee; anders de melding van de terminal.
    """
    leeg: dict[str, object] = {
        "terminal_message": "",
        "terminal_message_number": 0,
        "questions": None,
        "receipts": False,
    }
    if payment is None or not payment.pos_reference:
        return leeg
    # ``receipts``: deze pin loopt bij een aanbieder met bonnen. Landt de uitkomst via een
    # notificatie, dan is er bij de volgende check geen lopende pin meer en haalt de kassa
    # de vragen bij de bon-API op.
    leeg = {**leeg, "receipts": True}
    receipt = receipt_for_payment(tenant, payment.pk)
    if receipt is not None:
        return {**leeg, "questions": pin_questions(receipt)}
    return {
        **leeg,
        "terminal_message": str(payment.pos_terminal_message or ""),
        "terminal_message_number": int(payment.pos_terminal_message_number or 0),
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pin_cancel(request: HttpRequest) -> JsonResponse:
    """Annuleer een onbetaalde pinbetaling: stop de terminal + zet order op cancelled.

    Fail-closed: een al betaalde order of een betaling die nog op de terminal wordt
    verwerkt (Mollie weigert de cancel) -> 409 (nette correctie-melding, lokaal niets
    geannuleerd); een echte Mollie-fout bij het stoppen -> 502.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = QrOrderRefSerializer(data=payload)
    if not serializer.is_valid():
        return JsonResponse({"detail": serializer.errors}, status=400)

    try:
        cancel_pin_sale(tenant=tenant, order_id=serializer.validated_data["order_id"])
    except PinSaleError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except Exception:
        logger.exception("kassa_pin_cancel_failed")
        return JsonResponse(
            {"detail": gettext("Annuleren is niet gelukt. Probeer opnieuw.")}, status=502
        )
    return JsonResponse({"cancelled": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_pin_cancel(request: HttpRequest) -> JsonResponse:
    """Breek een lopende AFHAAL-pinbetaling af; de afhaal-order blijft staan.

    Anders dan ``pin_cancel`` (counter-verkoop, dat de order op ``cancelled`` zet):
    een afhaal-order is een bestaande bestelling. Stopt alleen de pinpoging op de
    terminal + wist de settle-marker (``cancel_pin_for_pickup``); de order blijft
    ``ready_pickup``. Fail-closed bij een al betaalde order.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = QrOrderRefSerializer(data=payload)
    if not serializer.is_valid():
        return JsonResponse({"detail": serializer.errors}, status=400)

    try:
        cancel_pin_for_pickup(tenant=tenant, order_id=serializer.validated_data["order_id"])
    except PickupSettleError as exc:
        # Al betaald/afgerond -> nette 409 (geld is binnen).
        return JsonResponse({"detail": str(exc)}, status=409)
    except PinSaleError as exc:
        # Betaling al voltooid of nog op de terminal in verwerking -> 409.
        return JsonResponse({"detail": str(exc)}, status=409)
    except Exception:
        logger.exception("kassa_pickup_pin_cancel_failed")
        return JsonResponse(
            {"detail": gettext("Afbreken is niet gelukt. Probeer opnieuw.")}, status=502
        )
    return JsonResponse({"cancelled": True})
