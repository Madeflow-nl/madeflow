"""Meldingen voor de eigenaar over een pinbetaling die aandacht vraagt (CCV_5b).

Twee situaties waarin geld en bestelling uit elkaar kunnen lopen zonder dat iemand het
ziet: de aanbieder weet de uitkomst zelf niet ("niet bevestigd"), en er komt geld binnen
op een betaling die hier al dood was. Via het bestaande meldingskanaal (``alerts``).

Een melding mag een betaling nooit tegenhouden: elke fout wordt gelogd en geslikt, net als
bij het logboek van de pinpoging. Geen kaart- of bongegevens in de tekst.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.urls import reverse

from core.logging import get_logger

if TYPE_CHECKING:
    from payments.models import Payment

logger = get_logger(__name__)

ALERT_UNCONFIRMED = "pin_unconfirmed"
ALERT_PAID_AFTER_DEAD = "pin_paid_after_dead"
ALERT_DOUBLE_PAYMENT = "pin_double_payment"
_RELATED = "payment"


def _create_once(
    payment: Payment, alert_type: str, title: str, message: str, link: str = ""
) -> None:
    """Eén open melding per betaling en soort; een herhaling maakt geen stapel."""
    from alerts.models import Alert

    order = payment.order
    if order is None:
        return
    exists = Alert.objects.filter(
        tenant=order.tenant,
        alert_type=alert_type,
        related_object_type=_RELATED,
        related_object_id=payment.pk,
        is_read=False,
    ).exists()
    if exists:
        return
    Alert.objects.create(
        tenant=order.tenant,
        alert_type=alert_type,
        title=title,
        message=message,
        link=link or f"/orders/{order.pk}/",
        related_object_type=_RELATED,
        related_object_id=payment.pk,
    )


def unconfirmed_list_url() -> str:
    """Het adres van de lijst in de backoffice.

    Tegen de urlconf van de backoffice zelf: deze melding ontstaat meestal op de kassa-host
    (statuscheck, notificatie), en daar bestaat de namespace ``orders`` niet.
    """
    return reverse("orders:pin_niet_bevestigd", urlconf=settings.ROOT_URLCONF)


def _bedrag(payment: Payment) -> str:
    return f"{payment.amount:.2f}".replace(".", ",")


def alert_unconfirmed_pin(payment: Payment) -> None:
    """Meld dat de aanbieder niet kan zeggen of deze pin betaald is."""
    # audit: geen gebruikersactie - melding uit een uitspraak van de aanbieder of de opruimtaak
    try:
        order = payment.order
        nummer = order.order_number if order else ""
        _create_once(
            payment,
            ALERT_UNCONFIRMED,
            f"Pinbetaling niet bevestigd ({nummer})",
            f"De pinterminal kon niet bevestigen of EUR {_bedrag(payment)} voor bestelling "
            f"{nummer} betaald is. De bestelling staat niet als betaald. Kijk bij je "
            "betaalaanbieder of het geld binnen is, en handel de betaling daarna af.",
            # Naar de lijst waar de eigenaar hem afhandelt, niet naar de bestelling.
            link=unconfirmed_list_url(),
        )
    except Exception:  # noqa: BLE001 - geld gaat voor de melding; zie docstring van de module
        logger.exception("pin_alert_failed", payment_id=payment.pk, alert=ALERT_UNCONFIRMED)


def alert_paid_after_dead_pin(payment: Payment) -> None:
    """Meld dat er geld binnenkwam op een pinbetaling die hier al mislukt of ingetrokken was."""
    # audit: geen gebruikersactie - melding uit een uitspraak van de aanbieder
    try:
        order = payment.order
        nummer = order.order_number if order else ""
        _create_once(
            payment,
            ALERT_PAID_AFTER_DEAD,
            f"Pinbetaling alsnog binnen ({nummer})",
            f"Er is EUR {_bedrag(payment)} gepind voor bestelling {nummer}, terwijl die betaling "
            "hier al als mislukt of ingetrokken stond. Het geld is binnen, maar de bestelling "
            "staat niet als betaald. Controleer of de klant dubbel heeft betaald en of er "
            "iets terug moet.",
        )
    except Exception:  # noqa: BLE001 - geld gaat voor de melding
        logger.exception("pin_alert_failed", payment_id=payment.pk, alert=ALERT_PAID_AFTER_DEAD)


def alert_double_payment(payment: Payment) -> None:
    """Meld dat deze pin betaald is terwijl de bestelling al langs een andere weg voldaan was."""
    # audit: geen gebruikersactie - melding uit een uitspraak van de aanbieder
    try:
        order = payment.order
        nummer = order.order_number if order else ""
        _create_once(
            payment,
            ALERT_DOUBLE_PAYMENT,
            f"Mogelijk dubbel betaald ({nummer})",
            f"Er is EUR {_bedrag(payment)} gepind voor bestelling {nummer}, terwijl die al op een "
            "andere manier was afgerekend. Controleer of de klant twee keer heeft betaald en "
            "geef zo nodig geld terug.",
        )
    except Exception:  # noqa: BLE001 - geld gaat voor de melding
        logger.exception("pin_alert_failed", payment_id=payment.pk, alert=ALERT_DOUBLE_PAYMENT)


def close_unconfirmed_pin_alert(payment: Payment) -> None:
    """Sluit de melding "niet bevestigd" zodra de betaling een uitkomst heeft."""
    # audit: geen gebruikersactie - volgt de overgang die het logboek van de pinpoging vastlegt
    try:
        from alerts.models import Alert

        order = payment.order
        if order is None:
            return
        Alert.objects.filter(
            tenant=order.tenant,
            alert_type=ALERT_UNCONFIRMED,
            related_object_type=_RELATED,
            related_object_id=payment.pk,
            is_read=False,
        ).update(is_read=True)
    except Exception:  # noqa: BLE001 - geld gaat voor de melding
        logger.exception("pin_alert_failed", payment_id=payment.pk, alert="close")
