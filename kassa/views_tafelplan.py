"""Kassa-tafelplan-views (horeca-prototype).

De HTTP-schil rond :pymod:`kassa.services.tafelplan`: de zaal opslaan en lezen,
een tafel openen, bijbestellen en afrekenen. Gating spiegelt de andere
kassa-endpoints (ingelogd + cashier-rol + POST-only); input loopt altijd via een
DRF-serializer (ADR-0002), de fail-closed regel zit in de service.
"""

from __future__ import annotations

import json
from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers import (
    FloorElementsSerializer,
    FloorPlanSerializer,
    FloorSizeSerializer,
    TableBitcoinStartSerializer,
    TableCancelSerializer,
    TableEditLinesSerializer,
    TableLinesSerializer,
    TableMergeSerializer,
    TableMoveSerializer,
    TableOpenSerializer,
    TablePaymentCancelSerializer,
    TablePinStartSerializer,
    TableQrStartSerializer,
    TableReceiptSerializer,
    TableReleaseSerializer,
    TableSettleSerializer,
    TableSplitPaySerializer,
    TableTipSerializer,
)
from kassa.services.balierekening import list_balie
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, get_active_device, toestel_van
from kassa.services.floorplan import (
    FloorPlanError,
    element_state,
    floor_shape,
    floor_size,
    list_elements,
    save_elements,
    save_floor_size,
)
from kassa.services.tafel_annuleren import cancel_table
from kassa.services.tafel_betalen import (
    cancel_bitcoin_for_table,
    cancel_pin_for_table,
    cancel_qr_for_table,
    start_bitcoin_for_table,
    start_qr_for_table,
)
from kassa.services.tafel_keuzes import verrijk_tafelbon
from kassa.services.tafel_kortenaam import met_korte_namen
from kassa.services.tafel_samenvoegen import merge_tables
from kassa.services.tafel_standaardrij import ensure_default_tables
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    add_tip_to_table,
    edit_table_lines,
    list_tables,
    move_table,
    open_table,
    open_tables_overview,
    release_table,
    save_floor_plan,
    settle_table,
    split_pay_table,
    start_pin_for_table,
    table_receipt,
    table_state,
)
from kassa.services.upsell import UpsellError
from orders.services.order_status import InvalidTransitionError
from payments.services_terminal import PosPaymentError

logger = get_logger(__name__)


def _payload(request: HttpRequest) -> dict[str, Any] | None:
    """Lees de JSON-body; None bij onleesbare JSON (-> 400 in de view)."""
    try:
        parsed = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def tables_list(request: HttpRequest) -> JsonResponse:
    """Het tafelplan met de staat per tafel: plek, vorm, bezet en het bedrag."""
    tenant = request.tenant  # type: ignore[attr-defined]
    # Bewust GEEN ensure_default_tables hier: deze GET pollt elke 30 seconden, en
    # data aanmaken op een poll zou de eigenaar die zijn zaal leegmaakt om hem
    # opnieuw te tekenen stil overrulen. De standaardrij ontstaat op een expliciete
    # POST, zie table_standaardrij.
    tafels = met_korte_namen([table_state(table) for table in list_tables(tenant=tenant)])
    balie = met_korte_namen([table_state(table) for table in list_balie(tenant=tenant)])
    return JsonResponse({"tafels": tafels, "balie": balie})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_standaardrij(request: HttpRequest) -> JsonResponse:
    """Zorg dat er tafels zijn om uit te kiezen, en geef ze terug.

    Aangeroepen door "Tafel opslaan": dat is de eerste horeca-handeling en die
    mag nooit op een lege zaal stuiten. Idempotent, en een bakkerij die zijn zaal
    al getekend heeft krijgt er niets bij.

    Een POST en geen GET: dit maakt data aan, en dat hoort niet in een poll.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    tafels = met_korte_namen([table_state(table) for table in ensure_default_tables(tenant=tenant)])
    return JsonResponse({"tafels": tafels})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def floor_plan_save(request: HttpRequest) -> JsonResponse:
    """Sla de getekende zaal op. Alleen de eigenaar tekent het plan.

    De lijst is het volledige plan; ontbrekende tafels worden verwijderd, tenzij
    ze bezet zijn (service weigert, 409).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = FloorPlanSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        tafels = save_floor_plan(
            tenant=tenant,
            actor=cast("Any", request.user),
            tafels=serializer.validated_data["tafels"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    return JsonResponse({"tafels": [table_state(table) for table in tafels]})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def floor_elements(request: HttpRequest) -> JsonResponse:
    """De bouwlaag plus de afmeting van de zaal zelf."""
    tenant = request.tenant  # type: ignore[attr-defined]
    elementen = [element_state(el) for el in list_elements(tenant=tenant)]
    breedte, diepte = floor_size(tenant=tenant)
    return JsonResponse(
        {
            "elementen": elementen,
            "breedte": breedte,
            "diepte": diepte,
            "vorm": floor_shape(tenant=tenant),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def floor_size_save(request: HttpRequest) -> JsonResponse:
    """Zet de afmeting van de zaal. Alleen de eigenaar verbouwt."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = FloorSizeSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        breedte, diepte, vorm = save_floor_size(
            tenant=tenant,
            actor=cast("Any", request.user),
            breedte=serializer.validated_data["breedte"],
            diepte=serializer.validated_data["diepte"],
            vorm=serializer.validated_data["vorm"],
        )
    except FloorPlanError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse({"breedte": breedte, "diepte": diepte, "vorm": vorm})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def floor_elements_save(request: HttpRequest) -> JsonResponse:
    """Sla de hele bouwlaag op. Alleen de eigenaar verbouwt de zaal.

    De lijst is de volledige zaal; ontbrekende elementen verdwijnen. Tafels
    lopen via een eigen endpoint en blijven hier ongemoeid.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = FloorElementsSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        elementen = save_elements(
            tenant=tenant,
            actor=cast("Any", request.user),
            elementen=serializer.validated_data["elementen"],
        )
    except FloorPlanError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse({"elementen": [element_state(el) for el in elementen]})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_open(request: HttpRequest) -> JsonResponse:
    """Open een tafel met de eerste regels; maakt de echte bestelling aan."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableOpenSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        order = open_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=data["table_id"],
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            toestel=toestel_van(request),
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(
        {"order_id": order.pk, "order_number": order.order_number, "total": str(order.total)}
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_add_lines(request: HttpRequest) -> JsonResponse:
    """Bestel bij op een lopende tafel; de tafel blijft de hele tijd bestaan."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableLinesSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        result = add_lines_to_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=data["table_id"],
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            toestel=toestel_van(request),
        )
    except (TableError, UpsellError) as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(result)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_settle(request: HttpRequest) -> JsonResponse:
    """Reken de tafel af (hele bedrag) en geef hem vrij."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableSettleSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        order = settle_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=data["table_id"],
            method=data["method"],
            toestel=toestel_van(request),
        )
    except (TableError, InvalidTransitionError) as exc:
        # Een order die intussen een andere kant op is gegaan (afgerond, geannuleerd)
        # is geen serverfout maar een botsing: nette 409 met de reden erbij.
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse({"order_id": order.pk, "total": str(order.total), "status": order.status})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_edit_lines(request: HttpRequest) -> JsonResponse:
    """Corrigeer de regels van een lopende tafel (aantal aanpassen of eraf)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableEditLinesSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        resultaat = edit_table_lines(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=serializer.validated_data["table_id"],
            lines=serializer.validated_data["lines"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(resultaat)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_move(request: HttpRequest) -> JsonResponse:
    """Verhuis een gezelschap naar een andere, vrije tafel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableMoveSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        naar = move_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            van_id=serializer.validated_data["van_id"],
            naar_id=serializer.validated_data["naar_id"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    return JsonResponse({"table_id": naar.pk, "naam": naar.naam})


def _tafel_betaling(
    request: HttpRequest, serializer_class: Any, start: Any, **extra: Any
) -> JsonResponse:
    """De gedeelde schil van de vier tafel-betaal-endpoints.

    Zelfde discipline als pin aan tafel: JSON lezen, serializer, service, en een
    TableError wordt een 409 met de reden erin. Een node- of Mollie-storing wordt
    een 502: het is geen verwijt aan de kassier en de tafel blijft gewoon staan.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = serializer_class(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        data = start(
            tenant=tenant,
            actor=cast("Any", request.user),
            **serializer.validated_data,
            **extra,
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except Exception:
        logger.exception("kassa_tafel_betaling_mislukt")
        return JsonResponse(
            {"detail": gettext("De betaling kon niet gestart worden. Probeer opnieuw.")}, status=502
        )

    return JsonResponse(data or {"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_qr_start(request: HttpRequest) -> JsonResponse:
    """Start een QR-betaling voor wat er nog op de tafel openstaat."""
    return _tafel_betaling(
        request,
        TableQrStartSerializer,
        start_qr_for_table,
        redirect_url=request.build_absolute_uri("/betaald/"),
        webhook_url=request.build_absolute_uri("/api/payments/webhook/"),
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_qr_cancel(request: HttpRequest) -> JsonResponse:
    """Breek de lopende tafel-QR af. De tafel blijft bezet."""
    return _tafel_betaling(request, TablePaymentCancelSerializer, cancel_qr_for_table)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_bitcoin_start(request: HttpRequest) -> JsonResponse:
    """Start een Lightning-betaling voor wat er nog op de tafel openstaat."""
    return _tafel_betaling(
        request,
        TableBitcoinStartSerializer,
        start_bitcoin_for_table,
        redirect_url=request.build_absolute_uri("/betaald/"),
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_bitcoin_cancel(request: HttpRequest) -> JsonResponse:
    """Breek de lopende Lightning-betaling af. De tafel blijft bezet."""
    return _tafel_betaling(request, TablePaymentCancelSerializer, cancel_bitcoin_for_table)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_pin_cancel(request: HttpRequest) -> JsonResponse:
    """Breek de lopende pin aan tafel af. De rekening en de tafel blijven staan.

    Eigen endpoint en NIET /api/pin/cancel/: dat annuleert de hele order, wat aan
    een tafel de rekening zelf is. Zelfde reden waarom afhaal een eigen
    pin-cancel heeft.
    """
    return _tafel_betaling(request, TablePaymentCancelSerializer, cancel_pin_for_table)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_merge(request: HttpRequest) -> JsonResponse:
    """Schuif de rekening van de ene tafel bij die van de andere. Niet terug te draaien."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableMergeSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        naar = merge_tables(
            tenant=tenant,
            actor=cast("Any", request.user),
            van_id=serializer.validated_data["van_id"],
            naar_id=serializer.validated_data["naar_id"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    return JsonResponse({"table_id": naar.pk, "naam": naar.naam})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_split_pay(request: HttpRequest) -> JsonResponse:
    """Boek een deelbetaling: een gast betaalt zijn stuk van de rekening."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableSplitPaySerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        resultaat = split_pay_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=serializer.validated_data["table_id"],
            method=serializer.validated_data["method"],
            amount=serializer.validated_data["amount"],
            toestel=toestel_van(request),
        )
    except (TableError, InvalidTransitionError) as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    return JsonResponse(resultaat)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_tip(request: HttpRequest) -> JsonResponse:
    """Zet een fooi op de rekening van een tafel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableTipSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        resultaat = add_tip_to_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=serializer.validated_data["table_id"],
            amount=serializer.validated_data["amount"],
            idempotency_key=serializer.validated_data["idempotency_key"],
        )
    except (TableError, UpsellError) as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(resultaat)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_receipt_view(request: HttpRequest) -> JsonResponse:
    """De bon van een tafel: tonen, en met een adres ook mailen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableReceiptSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        bon = table_receipt(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=serializer.validated_data["table_id"],
            email=serializer.validated_data["email"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    # Keuzeblad vanuit het tafelpaneel (ADR-0025): lijsten en keuzes per regel.
    bon = verrijk_tafelbon(tenant=tenant, table_id=serializer.validated_data["table_id"], bon=bon)
    return JsonResponse(bon)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def tables_open_overview(request: HttpRequest) -> JsonResponse:
    """Wat er nu openstaat in de zaal, met bedrag en wachttijd."""
    tenant = request.tenant  # type: ignore[attr-defined]
    return JsonResponse({"tafels": open_tables_overview(tenant=tenant)})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_pin_start(request: HttpRequest) -> JsonResponse:
    """Start een pinterminal-betaling voor het hele tafelbedrag.

    Spiegelt het afhaal-pinpad: dit toestel kiest de terminal, de webhook rondt
    af. De UI pollt daarna op de bestaande ``pin_status`` en kan met
    ``pin_cancel`` de terminal stoppen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TablePinStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    device = get_active_device(tenant, token) if token else None
    if device is None:
        return JsonResponse(
            {"detail": gettext("Dit toestel is niet bekend als kassa.")}, status=400
        )

    try:
        order, bedrag = start_pin_for_table(
            tenant=tenant,
            table_id=serializer.validated_data["table_id"],
            device=device,
            webhook_url=request.build_absolute_uri("/api/payments/webhook/"),
            idempotency_key=serializer.validated_data["idempotency_key"],
            amount=serializer.validated_data.get("amount"),
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except PosPaymentError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse({"order_id": order.pk, "bedrag": str(bedrag)})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def table_release(request: HttpRequest) -> JsonResponse:
    """Geef een tafel vrij waarvan de bestelling niet meer open staat."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableReleaseSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        table = release_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=serializer.validated_data["table_id"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    return JsonResponse({"table_id": table.pk, "naam": table.naam})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def table_cancel(request: HttpRequest) -> JsonResponse:
    """Annuleer een open tafel zonder af te rekenen (alleen de eigenaar, met reden)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    payload = _payload(request)
    if payload is None:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = TableCancelSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        table = cancel_table(
            tenant=tenant,
            actor=cast("Any", request.user),
            table_id=serializer.validated_data["table_id"],
            order_id=serializer.validated_data["order_id"],
            bedrag=serializer.validated_data["bedrag"],
            reden=serializer.validated_data["reden"],
        )
    except TableError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)

    return JsonResponse({"table_id": table.pk, "naam": table.naam})
