"""Order-status, rating en review-feedback endpoints (publiek, tracking-token).

``order_status_view``: GET met minimal PII voor de status-pagina.
``rate_product_view``: GET ster-rating via querystring vanuit emails.
``submit_review_feedback_view``: POST feedback bij negatieve review.

Alle drie publiek met tracking-token in de URL als authorisatie. ``rate``
en ``feedback`` schakelen DRF auth uit en gebruiken ratelimit per IP.

Een beoordeling wordt vastgelegd in de audit trail op de BESTELLING, nooit op de klant:
de klant-tijdlijn leest ``ActivityLog`` op ``target_type="customer"`` en zou de
beoordeling dan dubbel tonen (de ``ProductRating`` is daar al de leesbron).
Privacy: geen IP-adres of user-agent; ``log_activity`` krijgt geen request.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext, gettext_noop
from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers import OrderStatusSerializer
from core.constants import BEOORDELING_KLACHT_TOT_STERREN
from core.logging import get_logger
from core.services.activity_log import log_activity
from core.services.host_urls import host_url
from orders.models import Order

logger = get_logger(__name__)

ACTIE_BEOORDELING = "beoordeling_gegeven"
# Copy op de dankpagina bij een beoordeling die als klacht telt. Twee en lager is een
# teleurstelling, drie is een eerlijk oordeel dat nog geen compliment is: dezelfde vraag,
# een andere toon. Hele zinnen, geen fragmenten (ADR-0010). Vertaald bij het renderen (81T014).
KLACHT_COPY: dict[bool, tuple[str, str]] = {
    True: (
        gettext_noop("Dat vinden we jammer"),
        gettext_noop("Wil je ons vertellen wat er beter kan?"),
    ),
    False: (
        gettext_noop("Dank je voor je eerlijke oordeel"),
        gettext_noop("Wat had er volgens jou beter gekund?"),
    ),
}
ACTIE_BEOORDELING_TEKST = "beoordeling_toegelicht"

_EMOJI_MAP: dict[int, str] = {
    1: "\U0001f615",
    2: "\U0001f610",
    3: "\U0001f642",
    4: "\U0001f60a",
    5: "\U0001f929",
}


@ratelimit(key="ip", rate="10/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def order_status_view(request: Any, tracking_token: str) -> Response:
    """
    Public order status endpoint.

    Requires a valid tracking token (UUID). Returns order status with minimal PII.
    Rate limited to 10 requests per minute per IP.
    """
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)
    if not order:
        return Response({"error": "Order not found."}, status=http_status.HTTP_404_NOT_FOUND)
    serializer = OrderStatusSerializer(order)
    response = Response(serializer.data)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


@ratelimit(key="ip", rate="10/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@authentication_classes([])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
def rate_product_view(request: Any, tracking_token: str) -> HttpResponse | Response:
    """
    Public product rating endpoint.

    Accepts star rating via query params, saves ProductRating, and renders
    a thank-you page with positive/negative scenario.
    """
    from django.db import IntegrityError, transaction

    from products.models import ProductRating

    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)
    if not order:
        return Response({"error": "Order not found."}, status=http_status.HTTP_404_NOT_FOUND)

    product_id = request.query_params.get("product")
    stars_str = request.query_params.get("stars")

    if not product_id or not stars_str:
        return Response(
            {"error": "Missing product or stars parameter."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    try:
        stars = int(stars_str)
    except ValueError:
        return Response(
            {"error": "Stars must be a number."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    if stars < 1 or stars > 5:
        return Response(
            {"error": "Stars must be between 1 and 5."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    # Check product is in the order
    order_line = order.lines.filter(product_id=product_id).first()
    if not order_line:
        return Response(
            {"error": "Product not in this order."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    # Save rating (idempotent: IntegrityError means already rated)
    already_rated = False
    rating: ProductRating | None = None
    try:
        with transaction.atomic():
            rating = ProductRating.objects.create(
                product_id=int(product_id),
                order=order,
                customer=order.customer,
                stars=stars,
            )
    except IntegrityError:
        already_rated = True
        rating = ProductRating.objects.filter(product_id=int(product_id), order=order).first()
        if rating:
            stars = rating.stars

    if not already_rated:
        _log_beoordeling(order, rating, ACTIE_BEOORDELING)
    return _render_thank_you(request, order, rating, stars, already_rated)


def _log_beoordeling(order: Order, rating: Any, action: str) -> None:
    """Leg een beoordeling vast in de audit trail. Fail-open: gooit nooit.

    Contract: het target is de bestelling, nooit de klant (zie de module-docstring).
    Zonder tenant of rating gebeurt er niets. De reactietekst gaat niet mee in
    ``changes``: die staat al op de ``ProductRating`` en in de alert.
    """
    if rating is None or order.tenant is None:
        return
    try:
        log_activity(
            tenant=order.tenant,
            actor=None,
            action=action,
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or str(order.pk),
            changes={"sterren": rating.stars, "product": rating.product.name},
        )
    except Exception:  # noqa: BLE001 - loggen mag het bedankscherm nooit breken
        logger.warning("beoordeling_log_failed", action=action, exc_info=True)


def _render_thank_you(
    request: Any,
    order: Order,
    rating: Any,
    stars: int,
    already_rated: bool,
) -> HttpResponse:
    """Render the review thank-you page with positive/negative scenario."""

    tenant = order.tenant
    is_negative = stars <= BEOORDELING_KLACHT_TOT_STERREN
    klacht_titel, klacht_vraag = KLACHT_COPY[stars <= 2]
    google_place_id = tenant.google_place_id if tenant else ""
    google_review_url = ""
    if google_place_id:
        google_review_url = f"https://search.google.com/local/writereview?placeid={google_place_id}"

    context: dict[str, Any] = {
        "star_rating": stars,
        "emoji": _EMOJI_MAP.get(stars, ""),
        "is_negative": is_negative,
        "klacht_titel": gettext(klacht_titel),
        "klacht_vraag": gettext(klacht_vraag),
        "already_rated": already_rated,
        "google_place_id": google_place_id,
        "google_review_url": google_review_url,
        "rating_id": rating.pk if rating else None,
        "tracking_token": str(order.tracking_token) if order.tracking_token else "",
    }
    return render(request, "webshop/review_thank_you.html", context)


@ratelimit(key="ip", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
def submit_review_feedback_view(request: Any, tracking_token: str) -> HttpResponse | Response:
    """
    Accept feedback text for a negative review.

    Saves feedback on the ProductRating and creates an alert for the baker.
    """
    from alerts.services import AlertService
    from core.constants import ALERT_TYPE_NEGATIVE_REVIEW
    from products.models import ProductRating

    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)
    if not order:
        return Response({"error": "Order not found."}, status=http_status.HTTP_404_NOT_FOUND)

    rating_id = request.data.get("rating_id")
    feedback_text = request.data.get("feedback", "").strip()

    if not rating_id or not feedback_text:
        return Response(
            {"error": "Missing rating_id or feedback."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    rating = ProductRating.objects.filter(pk=rating_id, order=order).first()
    if not rating:
        return Response(
            {"error": "Rating not found."},
            status=http_status.HTTP_404_NOT_FOUND,
        )

    rating.feedback = feedback_text
    rating.save(update_fields=["feedback"])
    _log_beoordeling(order, rating, ACTIE_BEOORDELING_TEKST)

    tenant = order.tenant
    if tenant:
        # Dit request draait op het webshop-domein (shop.urls), waar orders:detail niet
        # bestaat: expliciet tegen de backoffice-urlconf reversen, met het backoffice-domein.
        order_link = tenant.get_backoffice_url() + reverse(
            "orders:detail",
            kwargs={"order_id": order.pk},
            urlconf="bakery_backoffice.urls",
        )
        AlertService.create(
            tenant=tenant,
            alert_type=ALERT_TYPE_NEGATIVE_REVIEW,
            title=f"Negatieve review op bestelling #{order.order_number}",
            message=feedback_text,
            link=order_link,
            related_object_type="order",
            related_object_id=order.pk,
        )

    context: dict[str, Any] = {
        "star_rating": rating.stars,
        "emoji": _EMOJI_MAP.get(rating.stars, ""),
        "is_negative": True,
        "feedback_submitted": True,
        "tracking_token": str(order.tracking_token) if order.tracking_token else "",
    }
    return render(request, "webshop/review_thank_you.html", context)


def _get_status_page_url(order: Order, tracking_token: str) -> str:
    """Build the customer-facing status page URL.

    Niet aangeroepen binnen api/. Kandidaat voor verwijdering in 3.2.6
    cleanup-commit na grep-confirmatie buiten api/.
    """
    tenant = order.tenant
    shop_domain = tenant.get_shop_domain() if tenant and tenant.domain else ""
    if shop_domain:
        return f"{host_url(shop_domain)}/bestelling/{tracking_token}/"
    try:
        return reverse("shop-order-status", kwargs={"tracking_token": tracking_token})
    except NoReverseMatch:
        return "/"
