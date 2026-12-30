"""Views voor de kassa-POS-webapp (kassa.<tenant>).

Er is GEEN middleware die `kassa.urls` automatisch afschermt - bescherming
hangt per view aan `@login_required` + `@role_required`. Elke kassa-view MOET
dus expliciet beide decorators dragen. Tenant komt via `request.tenant`
(gezet door `TenantRoutingMiddleware` op basis van de host).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

from django.contrib.auth.decorators import login_required
from django.core.serializers.json import DjangoJSONEncoder
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from rest_framework.exceptions import ValidationError

from core.logging import get_logger
from core.mixins import has_minimum_role, role_required
from core.models import TenantStaff
from kassa.rechten import mag_request
from kassa.serializers import (
    CheckoutSerializer,
    HeldCartIdSerializer,
    PickupQrStartSerializer,
    PickupSettleSerializer,
    PlaceOrderSerializer,
    QrOrderRefSerializer,
    QrStartSerializer,
    RetourSerializer,
    SaveHeldCartSerializer,
    UpsellLinesSerializer,
)
from kassa.serializers_korting import kassa_korting_uit
from kassa.services import kassaprint
from kassa.services.cadeaubon import bonregels_voor_kassa
from kassa.services.checkout import (
    QrCancelError,
    cancel_qr_sale,
    checkout_counter_sale,
    place_order_for_later,
    qr_sale_state,
    start_qr_sale,
)
from kassa.services.device_trust import toestel_van
from kassa.services.held_cart import (
    discard_held_cart,
    list_held_carts,
    resume_held_cart,
    save_held_cart,
)
from kassa.services.lost_sale import register_lost_sale, undo_lost_sale
from kassa.services.pickup import (
    PickupSettleError,
    cancel_qr_for_pickup,
    settle_pickup,
    start_qr_for_pickup,
)
from kassa.services.retour import process_retour
from kassa.services.toestel_categorieen import snelle_categorieen_voor
from kassa.services.uitstraling import uitstraling_voor
from kassa.services.upsell import UpsellError, add_upsell_lines
from orders.models import Order
from orders.services.boekketen_rem import factuur_betalen_aan
from orders.services.losse_bon import losse_bon_of_none
from payments.counter_payment_service import CounterPaymentError
from payments.methode_naam import online_betaalnaam
from payments.services_ccv_softpos import is_softpos_terminal

if TYPE_CHECKING:
    from uuid import UUID

    from django.contrib.auth.models import User
    from django.http import HttpRequest

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def kassa_landing(request: HttpRequest) -> HttpResponse:
    """Render de POS-shell met de drie modi-tabs (Verkoop/Bestelling/Afhalen).

    Skelet: de tabs zijn nog leeg (functionaliteit komt in COMMIT_2+).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    from kassa.models import KassaSettings, Table
    from kassa.services.checkout import effective_free_amount_cap
    from kassa.services.device_trust import (
        DEVICE_TOKEN_COOKIE,
        get_active_device,
        set_device_cookie,
    )
    from orders.models import FreeLinePreset, PickupLocation
    from payments.models import MollieTerminal
    from products.models import VatCategory

    pickup_locations = [
        {"id": loc.pk, "name": loc.name}
        for loc in PickupLocation.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
    ]
    # Vrije verkoop (COMMIT_7): de actieve presets + de tenant-BTW-categorieen voeden
    # de "Los bedrag"-knoppenrij + de "Overig"-tarief-keuze (read-feed; de write-kant
    # zit in COMMIT_6). Tenant-gescoopt via for_tenant.
    free_line_presets = [
        {"id": p.pk, "name": p.name, "rate": str(p.vat_category.rate)}
        for p in FreeLinePreset.objects.for_tenant(tenant).active().select_related("vat_category")
    ]
    vat_categories = [
        {"id": v.pk, "name": v.name, "rate": str(v.rate)}
        for v in VatCategory.objects.for_tenant(tenant).order_by("rate")
    ]
    terminals = [
        {
            "id": terminal.pk,
            "label": terminal.label or terminal.mollie_terminal_id,
            "provider": terminal.provider,
            # Tap to Pay op dit toestel (C17); alleen waar als het slot open staat.
            "softpos": is_softpos_terminal(terminal),
            "location": terminal.location.name,
            "status": terminal.last_status or "",
            "status_label": "online" if terminal.last_status == "active" else terminal.last_status,
            "model": " ".join(part for part in [terminal.brand, terminal.model_naam] if part),
        }
        for terminal in MollieTerminal.objects.for_tenant(tenant)
        .select_related("location")
        .order_by("location__name", "label", "mollie_terminal_id")
    ]
    device_token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    device = get_active_device(tenant, device_token) if device_token else None
    selected_terminal_id = device.selected_terminal_id if device else None
    # Vergrendel-instellingen voor de auto-lock-timer + lock-na-verkoop (COMMIT_7).
    # get_or_create vangt oude tenants op die nog geen settings-rij hebben.
    kassa_settings, _ = KassaSettings.objects.get_or_create(tenant=tenant)
    # Meest-verkochte categorieën als directe quick-knoppen op het verkoopscherm
    # (A4). Gecachet in de service; JSON zodat de picker-factory ze inleest.
    # Vijf vooraan, dan "Meer" en een klein zoekveld; alle categorieën zijn één tik verder
    # (productowner 30 nov). Per toestel in te stellen, anders de vijf best verkochte.
    quick_category_slugs = snelle_categorieen_voor(tenant, toestel_van(request))
    # Bitcoin-knop: pure databasecheck (vlag + koppeling), bewust NIET
    # bitcoin_gate_open. Die pingt de node en dat hoort niet in het render-pad van
    # een kassascherm dat altijd direct open moet. Ligt de node plat, dan blijkt
    # dat bij de klik uit een nette 502.
    from pricing.services import bitcoin_configured

    bitcoin_available = bitcoin_configured(tenant)
    response = render(
        request,
        "kassa/shell.html",
        {
            "tenant": tenant,
            "pickup_locations_data": pickup_locations,
            "free_line_presets_data": free_line_presets,
            "vat_categories_data": vat_categories,
            "kassa_terminals_data": terminals,
            "selected_terminal_id": selected_terminal_id,
            "free_amount_cap": str(effective_free_amount_cap(kassa_settings)),
            "auto_lock_after_minutes": kassa_settings.auto_lock_after_minutes or 0,
            "lock_after_each_sale": kassa_settings.lock_after_each_sale,
            "quick_category_slugs_json": json.dumps(quick_category_slugs),
            "bitcoin_available": bitcoin_available,
            # Tegel en venster Cadeaubon (docs/features/kassa-cadeaubon.md).
            "cadeaubon_available": tenant.gift_vouchers_enabled,
            "cadeaubon_regels_data": bonregels_voor_kassa(tenant),
            "factuur_betalen_aan": factuur_betalen_aan(tenant),
            # "Zaal bewerken" is eigenaarswerk. De server-gate op
            # /api/tables/plan/ en /api/floor/save/ blijft leidend; dit voorkomt
            # alleen dat een cashier een knop ziet die hem 403 geeft.
            "kan_zaal_bewerken": has_minimum_role(request, TenantStaff.ROLE_OWNER),
            # Keuzeblad (ADR-0025): een balietoestel slaat "niet aan de balie"-lijsten over.
            "kassa_is_balie": bool(device and device.is_balie),
            # Orders op de handheld per toestel (PLAN_KASSA_HANDHELD C11); de CSS verbergt de tab.
            "kassa_orders_tonen": bool(device and device.orders_tonen),
            # Kop zoals de demo: de naam van dit toestel ("Balie 1"); zonder toestel niets.
            "toestel_naam": device.label if device else "",
            # Handheld met tafels start in Zaal (COMMIT_20); één exists-query.
            "heeft_tafels": Table.objects.for_tenant(tenant).filter(is_balie=False).exists(),
            "mag_dagrapport": mag_request(request, "dagrapport"),
            # Uitstraling per zaak (K5a): kleurset, logo, tegels; onbekend wordt de standaard.
            "uitstraling": uitstraling_voor(kassa_settings),
        },
    )
    # Sliding expiry: elk bezoek aan de kassa verlengt het vertrouwen van dit
    # toestel. Zonder dit verloopt de cookie 90 dagen na "onthoud mij" en verliest
    # een balie-iPad midden in een werkdag zijn pincode-unlock en zijn gekoppelde
    # pinterminal. Alleen voor een toestel dat nu al geldig is; een onbekend of
    # ingetrokken token krijgt niets terug (fail-closed).
    if device is not None:
        set_device_cookie(response, device_token)
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def checkout(request: HttpRequest) -> JsonResponse:
    """Reken een toonbankverkoop af: counter-order + betaling + (optioneel) bon.

    Input via `CheckoutSerializer` (ADR-0002). De tenant-scoped product-resolutie
    en business-rules zitten in `create_order`/`record_counter_payment`
    (ValueError/CounterPaymentError -> 400).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = CheckoutSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        losse_bon = losse_bon_of_none(tenant, data.get("extra_bij_order_id"))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    try:
        result = checkout_counter_sale(
            tenant=tenant,
            lines=data["lines"],
            method=data["method"],
            idempotency_key=data["idempotency_key"],
            receipt_email=data.get("receipt_email", ""),
            actor=request.user if request.user.is_authenticated else None,
            losse_bon=losse_bon,
            offline_afgerekend_op=data.get("offline_afgerekend_op"),
            korting=kassa_korting_uit(data.get("korting")),
            apparaat=toestel_van(request),
        )
    except (ValueError, CounterPaymentError) as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "order_number": result.order.order_number or "",
            "total": str(result.order.total),
            "method": result.payment.method,
            "receipt_sent": result.receipt_sent,
            "created": result.created,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def place_order(request: HttpRequest) -> JsonResponse:
    """Modus "Nieuwe bestelling": plaats een order voor later (afhalen/bezorgen).

    Hergebruikt `create_order` via `place_order_for_later`. Betaling nu
    (contant/pin) of later (cod). Input via `PlaceOrderSerializer`.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PlaceOrderSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        result = place_order_for_later(
            tenant=tenant,
            data=serializer.validated_data,
            actor=request.user,
            korting=kassa_korting_uit(serializer.validated_data.get("korting")),
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "order_number": result.order.order_number or "",
            "status": result.order.status,
            "created": result.created,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def retour(request: HttpRequest) -> JsonResponse:
    """Retour van een directe kassa-verkoop (COMMIT_4).

    Input via ``RetourSerializer``; de business-regels (counter+completed, reden
    verplicht, geen Mollie zonder paid payment, idempotent) staan fail-closed in
    ``process_retour``.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = RetourSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        order = process_retour(
            tenant=tenant,
            order_id=serializer.validated_data["order_id"],
            reden=serializer.validated_data["reden"],
            refund_methode=serializer.validated_data["refund_methode"],
            actor=request.user if request.user.is_authenticated else None,
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse({"order_id": order.pk, "status": order.status})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def qr_start(request: HttpRequest) -> JsonResponse:
    """Start een Online (QR) betaling: maak order + Mollie-payment, geef checkout-URL.

    De order wordt NIET hier op betaald gezet - dat doet de Mollie-webhook
    (fail-closed). De UI toont de checkout-URL als QR en pollt `qr_status`.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = QrStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        losse_bon = losse_bon_of_none(tenant, data.get("extra_bij_order_id"))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    redirect_url = request.build_absolute_uri("/betaald/")
    webhook_url = request.build_absolute_uri("/api/payments/webhook/")
    try:
        result = start_qr_sale(
            tenant=tenant,
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            redirect_url=redirect_url,
            webhook_url=webhook_url,
            receipt_email=data.get("receipt_email", ""),
            losse_bon=losse_bon,
            korting=kassa_korting_uit(data.get("korting")),
            actor=request.user if request.user.is_authenticated else None,
            toestel=toestel_van(request),
        )
    except ValueError as exc:
        # bv. product van andere tenant / niet beschikbaar, of een geweigerde korting
        return JsonResponse({"detail": str(exc)}, status=400)
    except Exception:
        logger.exception("kassa_qr_start_failed")
        return JsonResponse(
            {"detail": gettext("QR-betaling kon niet gestart worden. Probeer opnieuw.")}, status=502
        )

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "checkout_url": result.checkout_url,
            "qr_data_uri": result.qr_data_uri,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def qr_status(request: HttpRequest) -> JsonResponse:
    """Lichte status-poll voor de QR-UI. De afronding zelf doet de webhook."""
    tenant = request.tenant  # type: ignore[attr-defined]
    query = QrOrderRefSerializer(data=request.GET)
    if not query.is_valid():
        return JsonResponse({"detail": query.errors}, status=400)

    order = Order.objects.for_tenant(tenant).filter(pk=query.validated_data["order_id"]).first()
    if order is None:
        return JsonResponse({"detail": gettext("Onbekende order.")}, status=404)

    return JsonResponse(
        {
            "state": qr_sale_state(order),
            "order_number": order.order_number or "",
            "method_label": online_betaalnaam(order),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def qr_cancel(request: HttpRequest) -> JsonResponse:
    """Annuleer een onbetaalde QR-order (cashier klikt weg). Fail-closed bij betaald."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = QrOrderRefSerializer(data=payload)
    if not serializer.is_valid():
        return JsonResponse({"detail": serializer.errors}, status=400)

    try:
        cancel_qr_sale(tenant=tenant, order_id=serializer.validated_data["order_id"])
    except QrCancelError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    return JsonResponse({"cancelled": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_settle(request: HttpRequest) -> JsonResponse:
    """Afhaal-modus: reken een bestaande afhaal-order af en/of markeer afgehaald.

    ``mark_picked_up`` (al betaald) of ``settle_and_pickup`` (contant/pin nu).
    Input via `PickupSettleSerializer`; de business-rules zitten fail-closed in
    `settle_pickup` (PickupSettleError -> 409/400).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PickupSettleSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        order = settle_pickup(
            tenant=tenant,
            order_id=data["order_id"],
            action=data["action"],
            method=data.get("method", ""),
            receipt_email=data.get("receipt_email", ""),
            expected_total=data.get("expected_total"),
            amount=data.get("amount"),
        )
    except PickupSettleError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    if order.status == "completed":
        kassaprint.cadeaubonnen_na_afhalen(
            tenant=tenant, order=order, apparaat=toestel_van(request)
        )

    return JsonResponse(
        {
            "order_id": order.pk,
            "order_number": order.order_number or "",
            "status": order.status,
            "paid": order.is_paid,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_upsell(request: HttpRequest) -> JsonResponse:
    """Afhaal-modus: voeg extra artikelen toe aan een afhaal-order (upsell).

    Input via ``UpsellLinesSerializer`` (ADR-0002); de business-rules staan
    fail-closed in ``add_upsell_lines``. UpsellError (staat-conflict) -> 409;
    ValueError uit add_order_line (capaciteit/product/optie) -> 400. De
    respons levert ``new_total`` en ``openstaand_saldo`` - de UI rekent nooit
    zelf.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = UpsellLinesSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        result = add_upsell_lines(
            tenant=tenant,
            order_id=data["order_id"],
            lines=data["lines"],
            idempotency_key=data["idempotency_key"],
            actor=request.user if request.user.is_authenticated else None,
        )
    except UpsellError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse(result)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_qr_start(request: HttpRequest) -> JsonResponse:
    """Afhaal-modus: start een Online (QR) betaling tegen een bestaande afhaal-order.

    De order wordt NIET hier op betaald/afgehaald gezet - de Mollie-webhook doet
    dat via de `kassa_settle_on_payment`-marker (fail-closed). De UI pollt
    `qr_status` tot de order op `completed` staat.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = PickupQrStartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    redirect_url = request.build_absolute_uri("/betaald/")
    webhook_url = request.build_absolute_uri("/api/payments/webhook/")
    try:
        result = start_qr_for_pickup(
            tenant=tenant,
            order_id=data["order_id"],
            redirect_url=redirect_url,
            webhook_url=webhook_url,
            receipt_email=data.get("receipt_email", ""),
            expected_total=data.get("expected_total"),
            amount=data.get("amount"),
        )
    except PickupSettleError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except Exception:
        logger.exception("kassa_pickup_qr_start_failed")
        return JsonResponse(
            {"detail": gettext("QR-betaling kon niet gestart worden. Probeer opnieuw.")}, status=502
        )

    return JsonResponse(
        {
            "order_id": result.order.pk,
            "checkout_url": result.checkout_url,
            "qr_data_uri": result.qr_data_uri,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pickup_qr_cancel(request: HttpRequest) -> JsonResponse:
    """Breek een lopende afhaal-QR af (de order zelf blijft staan). Fail-closed bij betaald."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = QrOrderRefSerializer(data=payload)
    if not serializer.is_valid():
        return JsonResponse({"detail": serializer.errors}, status=400)

    try:
        cancel_qr_for_pickup(tenant=tenant, order_id=serializer.validated_data["order_id"])
    except PickupSettleError as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    return JsonResponse({"cancelled": True})


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate="5/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def qr_thanks(request: HttpRequest, token: UUID | None = None) -> HttpResponse:
    """Publieke bedankpagina waar Mollie de telefoon van de klant heen stuurt.

    Geen login: dit is de klant, niet de kassa-medewerker. Met token toont de
    pagina de order (bon, betaald-blok, media); de tokenloze route blijft de
    kale fallback-kaart voor in-flight QR's van voor de token-redirect.
    POST = bon-per-e-mail (Form aan de buitendeur, guards in mail_receipt);
    PRG zonder querystring: de verzonden-staat volgt uit Order.receipt_email.
    """
    from kassa.forms import ReceiptEmailForm
    from kassa.services.thanks import ReceiptMailError, mail_receipt, resolve_thanks_context

    tenant = getattr(request, "tenant", None)
    if token is None or tenant is None:
        return render(request, "kassa/qr_thanks.html", {"tenant": tenant})

    mail_form = ReceiptEmailForm(tenant=tenant)
    if request.method == "POST":
        order = Order.get_by_tracking_token(str(token), tenant)
        if order is None:
            ctx = resolve_thanks_context(str(token), tenant)
            return render(
                request, "kassa/qr_thanks.html", {"tenant": tenant, "ctx": ctx}, status=404
            )
        mail_form = ReceiptEmailForm(request.POST, tenant=tenant)
        if mail_form.is_valid():
            try:
                mail_receipt(order, mail_form.cleaned_data["email"])
            except ReceiptMailError:
                logger.warning("kassa_receipt_mail_refused", order_id=order.pk)
            return redirect(request.path)
        # Invalid adres: geen redirect, re-render met inline fout (geen mail).

    ctx = resolve_thanks_context(str(token), tenant)
    status = 404 if ctx.state == "not_found" else 200
    return render(
        request,
        "kassa/qr_thanks.html",
        {"tenant": tenant, "ctx": ctx, "mail_form": mail_form},
        status=status,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def lost_sale_register(request: HttpRequest) -> JsonResponse:
    """Registreer een nee-verkoop ('uitverkocht') voor vandaag: dag-teller +1.

    Geen input (de dag is server-side vandaag), dus geen serializer nodig; de view
    leest geen rauwe request-velden (ADR-0002 / geen-raw-POST voldaan).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    actor = request.user if request.user.is_authenticated else None
    count = register_lost_sale(tenant=tenant, actor=actor)
    return JsonResponse({"count": count})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def lost_sale_undo(request: HttpRequest) -> JsonResponse:
    """Maak de laatste 'uitverkocht'-tik van vandaag ongedaan (teller -1, nooit onder 0)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    actor = request.user if request.user.is_authenticated else None
    count = undo_lost_sale(tenant=tenant, actor=actor)
    return JsonResponse({"count": count})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def held_cart_save(request: HttpRequest) -> JsonResponse:
    """Sla het huidige mandje op als kladje ("tafel opslaan").

    Input via `SaveHeldCartSerializer` (ADR-0002); de fail-closed business-rule
    zit in `save_held_cart` (ValueError -> 400). De regels worden JSON-veilig
    gemaakt (Decimal -> str) voor de JSON-kolom.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = SaveHeldCartSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    # validated_data bevat Decimals (free_amount); maak JSON-serialiseerbaar voor de kolom.
    lines = json.loads(json.dumps(data["lines"], cls=DjangoJSONEncoder))

    try:
        held_cart = save_held_cart(
            tenant=tenant,
            cashier=cast("User", request.user),
            label=data["label"],
            lines=lines,
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    return JsonResponse({"id": held_cart.pk, "label": held_cart.label})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def sessie_check(request: HttpRequest) -> HttpResponse:
    """Is de kassa nog ingelogd? 204 zo ja; anders stuurt login_required door.

    sessie.js vraagt dit bij een tik op het scherm (hooguit om de paar seconden),
    zodat een verlopen sessie bij de eerste tik naar het pin-scherm gaat en niet pas
    bij afrekenen. Een GET buiten het kassascherm: verlengt de sessie niet.
    """
    return HttpResponse(status=204)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def held_cart_list(request: HttpRequest) -> JsonResponse:
    """Lijst de openstaande kladjes (tafels) van de tenant: label, aantal, tijd.

    Geen euro-totaal: de regels bewaren koop-intentie zonder prijzen; het bedrag
    verschijnt na terugladen (mandje herprijst). Eén tenant-scoped query.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    carts = [
        {
            "id": cart.pk,
            "label": cart.label,
            "line_count": len(cart.lines),
            "created_at": cart.created_at.isoformat(),
        }
        for cart in list_held_carts(tenant=tenant)
    ]
    return JsonResponse({"carts": carts})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def held_cart_discard(request: HttpRequest) -> JsonResponse:
    """Gooi een kladje weg. Input via `HeldCartIdSerializer`; onbekend/vreemd -> 404."""
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = HeldCartIdSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        discard_held_cart(
            tenant=tenant,
            held_cart_id=serializer.validated_data["held_cart_id"],
            actor=cast("User", request.user),
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=404)

    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def held_cart_resume(request: HttpRequest) -> JsonResponse:
    """Laad een kladje terug: geef de regels + label, verwijder het kladje.

    Delete-on-resume v1 onder rij-lock in `resume_held_cart` (anti-dubbel-grijpen).
    Input via `HeldCartIdSerializer`; onbekend/al-weg/vreemde tenant -> 404.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = HeldCartIdSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)

    try:
        result = resume_held_cart(
            tenant=tenant,
            held_cart_id=serializer.validated_data["held_cart_id"],
            actor=cast("User", request.user),
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=404)

    return JsonResponse({"lines": result.lines, "label": result.label})


def permission_denied(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """handler403 voor het kassa-subdomein.

    `role_required` raist `PermissionDenied`; deze handler rendert een
    standalone kassa-403 (zonder backoffice-chrome) zodat een ingelogde
    niet-cashier een nette pagina ziet i.p.v. een crash of kale 403.
    """
    tenant = getattr(request, "tenant", None)
    message = (
        str(exception)
        if exception and str(exception)
        else gettext("Je hebt geen toegang tot de kassa.")
    )
    return render(
        request,
        "kassa/403.html",
        {"tenant": tenant, "message": message},
        status=403,
    )
