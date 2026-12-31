"""Order-creatie endpoint voor de publieke webshop.

Centrale POST waar het bestelproces samenkomt. Dit is de dunne HTTP-schil naar
het kassa-sjabloon: serializer-validatie, Turnstile-botcheck, idempotency-replay
en de exceptie-naar-statuscode-vertaling leven hier; de checkout-flow (resolutie,
klant, order, betaling) leeft in ``orders.services.webshop_checkout``. Zie
``docs/features/webshop-checkout.md`` voor de lagen.

``verify_turnstile`` blijft op module-niveau geïmporteerd zodat externe tests via
``mock.patch("api.views.webshop_order.verify_turnstile")`` de juiste namespace
raken. De betaal- en afhaaldatum-afhandeling is naar de service verhuisd; de
bijbehorende mock-doelen staan in de docstring van
``orders.services.webshop_checkout``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.utils.translation import gettext
from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from accounts.utils import get_customer_account
from api.authentication.verified_session import VerifiedHostSessionAuthentication
from api.serializers import OrderCreateSerializer
from api.turnstile import turnstile_failed_body, verify_turnstile
from core.logging import get_logger
from gifts.services.checkout import gift_credential_from
from orders.services.bestelpoging_log import (
    REDEN_BOTCONTROLE,
    REDEN_CAPACITEIT,
    REDEN_TIJDSLOT_VOL,
    REDEN_VALIDATIE,
    log_afgekeurde_invoer,
    log_bestelpoging,
    reden_voor_fout,
)
from orders.services.capacity_error import CapacityError, klant_tekst
from orders.services.capacity_webshop import webshop_capacity_payload
from orders.services.checkout_content_version import ShownTextChanged
from orders.services.demo_checkout import demo_zonder_persoonsgegevens
from orders.services.slot_capacity import SlotFullError
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    place_webshop_order,
    replay_webshop_order,
)
from products.services.dough_hold import holder_id
from shop.services.winkel_voorbeeld import COOKIE as VOORBEELD_COOKIE
from shop.services.winkel_voorbeeld import voorbeeld_geldig

if TYPE_CHECKING:
    from accounts.models import CustomerAccount

logger = get_logger(__name__)


class _CsrfExemptSessionAuth(SessionAuthentication):  # type: ignore[misc]
    """Session auth without CSRF enforcement for public POST endpoints."""

    def enforce_csrf(self, request: Request) -> None:
        return


def _replay_response(
    request: Any, data: dict[str, Any], account: CustomerAccount | None
) -> Response | None:
    """Dezelfde replayvalidatie en HTTP-response bij een eerdere order en bij een race."""
    try:
        replay = replay_webshop_order(
            request.tenant,
            data.get("idempotency_key"),
            recurring_intent=data.get("recurring_intent"),
            account=account,
            client_ip=get_client_ip(request),
            gift=gift_credential_from(data),
        )
    except CheckoutValidationError as exc:
        log_bestelpoging(request, reden=REDEN_VALIDATIE, data=data, melding=exc.message)
        return Response({"error": gettext(exc.message)}, status=exc.status)
    if replay is not None:
        replay_data: dict[str, Any] = {
            "order_id": replay.order.id,
            "order_number": replay.order.order_number,
            "tracking_token": str(replay.order.tracking_token or ""),
            "total": str(replay.order.total),
            "total_tax": str(replay.order.total_tax),
        }
        if replay.checkout_url:
            replay_data["checkout_url"] = replay.checkout_url
        return Response(replay_data, status=http_status.HTTP_200_OK)

    return None


def _replay_after_duplicate(
    exc: IntegrityError, request: Any, data: dict[str, Any], account: CustomerAccount | None
) -> Response:
    """Alleen de bewezen unique-botsing; de service heeft zijn atomic al verlaten."""
    diagnostic = getattr(exc.__cause__, "diag", None)
    if getattr(diagnostic, "constraint_name", None) != "unique_idempotency_key_per_tenant":
        raise exc
    response = _replay_response(request, data, account)
    if response is None:
        raise exc
    return response


@ratelimit(key="ip", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([VerifiedHostSessionAuthentication])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
def create_order_view(request: Any) -> Response:
    """Maak een webshop-order aan (of geef bij een dubbele submit de bestaande terug).

    Valideert de input, verifieert Turnstile, kortsluit op idempotency-replay en
    delegeert de checkout-flow naar ``place_webshop_order``. Domein-excepties uit
    de service worden hier naar de bestaande HTTP-responses vertaald.
    """
    serializer = OrderCreateSerializer(data=request.data, context={"request": request})
    if not serializer.is_valid():
        logger.warning(
            "order_validation_failed",
            errors=serializer.errors,
            raw_keys=list(request.data.keys()) if isinstance(request.data, dict) else "not-dict",
        )
        log_afgekeurde_invoer(
            request, errors=serializer.errors, initial_data=serializer.initial_data
        )
        raise DRFValidationError(serializer.errors)
    # Demo: geen persoonsgegevens van bezoekers bewaren (orders/services/demo_checkout.py).
    data = demo_zonder_persoonsgegevens(request.tenant, serializer.validated_data)

    # 1. Turnstile verificatie
    if not verify_turnstile(data.get("turnstile_token")):
        body = turnstile_failed_body()
        log_bestelpoging(request, reden=REDEN_BOTCONTROLE, data=data, melding=body["error"])
        return Response(body, status=http_status.HTTP_403_FORBIDDEN)

    # 2. Idempotency-replay: bestaande order? Geef 'm terug met 200.
    idempotency_key = data.get("idempotency_key")
    recurring_intent = data.get("recurring_intent")
    account = get_customer_account(request) if recurring_intent is not None else None
    replay_response = _replay_response(request, data, account)
    if replay_response is not None:
        return replay_response

    # 3. Checkout-flow in de service-laag; account resolveert de view (HTTP/sessie).
    if account is None:
        account = get_customer_account(request)
    try:
        result = place_webshop_order(
            tenant=request.tenant,
            data=data,
            account=account,
            idempotency_key=idempotency_key,
            session_key=request.session.session_key,
            build_absolute_uri=request.build_absolute_uri,
            client_ip=get_client_ip(request),
            voorbeeld=voorbeeld_geldig(request.tenant, request.COOKIES.get(VOORBEELD_COOKIE)),
            # Taal uit de taalmiddleware (vrijgegeven, profiel of keuze); de service toetst
            # opnieuw tegen de vrijgave van deze tenant (COMMIT_49).
            language=request.LANGUAGE_CODE,
            # Het vastgehouden deeg hangt aan een identiteit in de sessie-DATA en
            # niet aan de sessie-sleutel: die wisselt als de klant onderweg
            # inlogt, en dan zou zijn eigen claim blijven hangen. Alleen opvragen
            # als deze bakkerij potten gebruikt; anders is er niets vast te
            # houden en zou het schrijven van de sessie queries kosten voor niets.
            dough_holder=(
                holder_id(request.session) if request.tenant.dough_pool_enabled else None
            ),
        )
    except IntegrityError as exc:
        return _replay_after_duplicate(exc, request, data, account)
    except CheckoutValidationError as exc:
        log_bestelpoging(request, reden=REDEN_VALIDATIE, data=data, melding=exc.message)
        return Response({"error": gettext(exc.message)}, status=exc.status)
    except ShownTextChanged as exc:
        # Geen order, betaling of mail; de checkout toont de actuele tekst opnieuw en
        # laat bevestigen (COMMIT_49C001/49C002). De uitleg zelf staat in de vertaalde UI.
        log_bestelpoging(request, reden=REDEN_VALIDATIE, data=data, melding="shown_text_changed")
        return Response(
            {"code": "shown_text_changed", "lines": exc.lines},
            status=http_status.HTTP_409_CONFLICT,
        )
    except SlotFullError as exc:
        # Eigen error-key zodat de checkout-toast de melding bij het afhaaltijd-veld toont.
        slot_msg = (
            f"Het tijdsblok {exc.start_time:%H:%M}-{exc.end_time:%H:%M} is net vol "
            "geraakt. Kies een ander blok."
        )
        log_bestelpoging(request, reden=REDEN_TIJDSLOT_VOL, data=data, melding=slot_msg)
        return Response({"pickup_time_start": [slot_msg]}, status=http_status.HTTP_400_BAD_REQUEST)
    except CapacityError as exc:
        # Zelfde ``error`` als voorheen, plus per probleem de mandje-producten en wat
        # er nog kan, zodat de checkout het bij de dag kan tonen (geen potnamen).
        log_bestelpoging(request, reden=REDEN_CAPACITEIT, data=data, melding=str(exc))
        weigering: dict[str, object] = {
            "error": klant_tekst(exc),
            "capacity_problems": webshop_capacity_payload(
                exc.problems, data["lines"], request.tenant
            ),
        }
        return Response(weigering, status=http_status.HTTP_400_BAD_REQUEST)
    except (ValueError, ValidationError) as exc:
        # ValidationError.message voor Django-excepties, str(exc) voor ValueError.
        error_msg = exc.message if isinstance(exc, ValidationError) else str(exc)
        log_bestelpoging(request, reden=reden_voor_fout(exc), data=data, melding=str(error_msg))
        return Response({"error": error_msg}, status=http_status.HTTP_400_BAD_REQUEST)

    # 4. Response (201)
    response_data: dict[str, Any] = {
        "order_id": result.order.id,
        "order_number": result.order.order_number,
        "tracking_token": result.plain_token,
        "total": str(result.order.total),
        "total_tax": str(result.order.total_tax),
    }
    if result.checkout_url:
        response_data["checkout_url"] = result.checkout_url
    if result.payment_error:
        response_data["payment_error"] = result.payment_error
    if result.demo_mode:
        response_data["demo_mode"] = True

    return Response(response_data, status=http_status.HTTP_201_CREATED)
