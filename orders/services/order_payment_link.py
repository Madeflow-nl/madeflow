"""Order-betaallink service: Mollie Payment Link direct aan een order.

Gespiegeld van ``orders/services/invoice_email.py`` ``create_invoice_payment_link``:
een order-gebonden betaalverzoek met dezelfde bounded-timeout-, idempotentie- en
fail-closed-semantiek. Bewust een aparte functie (factuur blijft factuur); de
webhook die deze link afhandelt is een eigen endpoint (COMMIT_2).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils import timezone

from core.logging import get_logger
from core.services.host_urls import host_url
from orders.services.invoice_email import MOLLIE_PAYMENT_TIMEOUT

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


# Korter dan dit heeft een nieuwe link geen zin: de order vervalt dan bijna.
MIN_LOOPTIJD = timedelta(hours=1)


def link_vervalt_op(order: Order) -> datetime:
    """Wanneer een nieuwe betaallink voor ``order`` moet verlopen.

    Een ``pending`` order wordt door ``cancel_expired_orders`` geannuleerd op
    aanmaakdatum + ``order_expiry_days``; de link verloopt op precies dat moment, ook
    als hij later opnieuw gestuurd wordt (koude blik 11 dec 2026, HOOG 1). Zo kan er
    niet betaald worden op een al geannuleerde order. Andere statussen (bv. een
    afgeronde ``not_paid``-order) vervallen niet automatisch: daar nu + termijn.
    """
    days = getattr(order.tenant, "order_expiry_days", 3) or 3
    if order.status == "pending" and order.created_at:
        return order.created_at + timedelta(days=days)
    return timezone.now() + timedelta(days=days)


def create_order_payment_link(order: Order, *, terug_pad: str = "") -> str | None:
    """Maak een Mollie Payment Link voor het betaalverzoek op ``order``.

    Waarheids-contract:
    - Retourneert de betaallink-URL, of ``None`` als er geen link gemaakt kon
      worden (geen Mollie-key, ordertotaal 0/leeg, of een API-fout/timeout).
    - **Idempotent**: is ``order.payment_link_url`` al gezet, dan retourneert die
      zonder nieuwe API-call (geen dubbele Mollie-link, geen dubbele kosten).
    - **Fail-closed**: ontbreekt de Mollie-key van ``order.tenant`` of is het
      ordertotaal 0/leeg, of heeft de order een sats-korting die nog met bitcoin
      betaald moet worden, dan stopt de functie zonder side-effect.
    - **Bounded timeout**: de client krijgt ``MOLLIE_PAYMENT_TIMEOUT`` mee; bij
      timeout of andere fout faalt de functie soft (``None``).
    De key komt uitsluitend uit ``order.tenant``; nooit een terugval op
    ``settings.MOLLIE_API_KEY`` (dan zou het geld op het platformaccount landen).
    Tenant-gescoopt: tenant A's order krijgt nooit tenant B's betaallink.
    ``terug_pad`` (optioneel, bv. ``/bestelling/<token>/``): waar Mollie de klant na
    betalen terugstuurt binnen de eigen winkel; leeg = de homepage van de winkel.
    """
    if order.payment_link_url:
        return order.payment_link_url

    from payments.language import ProviderLocaleError, mollie_locale_fields

    try:
        # Mollie payment links kennen geen `locale` (COMMIT_79/81): de hostte pagina volgt
        # de browsertaal. We toetsen de ordertaal wel, zodat een fout niet stil verdwijnt.
        taalvelden = mollie_locale_fields("payment_links", order.language)
    except ProviderLocaleError:
        logger.warning("order_payment_link_language", extra={"order_number": order.order_number})
        return None

    if not order.total or order.total <= 0:
        logger.info("order_payment_link_zero_total", extra={"order_number": order.order_number})
        return None

    if link_vervalt_op(order) <= timezone.now() + MIN_LOOPTIJD:
        # De order wordt zo automatisch geannuleerd: een link die dan nog betaalbaar is,
        # levert geld op een geannuleerde bestelling op.
        logger.info("order_payment_link_too_late", extra={"order_number": order.order_number})
        return None

    from promotions.services.policy import order_requires_bitcoin

    if order_requires_bitcoin(order):
        # Sats-korting: alleen bitcoin (docs/features/actiecodes.md); geen Mollie-link.
        logger.info("order_payment_link_bitcoin_only", extra={"order_number": order.order_number})
        return None

    tenant = order.tenant
    api_key = getattr(tenant, "mollie_api_key", "") or ""
    if not api_key:
        logger.info("order_no_mollie_key", extra={"order_number": order.order_number})
        return None

    try:
        from mollie.api.client import Client as MollieClient

        client = MollieClient(timeout=MOLLIE_PAYMENT_TIMEOUT)
        client.set_api_key(api_key)

        # Webhook op de shop-host van de tenant: settings.SITE_URL wijst op prod naar
        # een dode host, waardoor een betaling nooit als betaald binnenkwam.
        # get_shop_domain() valt zelf terug op <slug>.madeflow.nl, dus altijd aanroepen
        # (geen eigen domein-guard, zie order_pay_page.py).
        shop_domain = tenant.get_shop_domain()
        webhook_base = host_url(shop_domain) if shop_domain else settings.SITE_URL.rstrip("/")
        webhook_url = f"{webhook_base}/api/payments/order-webhook/"
        pad = terug_pad if terug_pad.startswith("/") else "/"
        redirect_url = f"{host_url(shop_domain)}{pad}" if shop_domain else settings.SITE_URL

        # Mollie weigert een expiresAt met microseconden ("The expire date is
        # invalid"), dus op hele seconden afronden.
        expires_at = link_vervalt_op(order).replace(microsecond=0).isoformat()

        payment_link = client.payment_links.create(
            {
                "amount": {"currency": "EUR", "value": f"{order.total_incl_vat:.2f}"},
                "description": f"Bestelling {order.order_number}",
                "redirectUrl": redirect_url,
                "webhookUrl": webhook_url,
                "expiresAt": expires_at,
                **taalvelden,
            }
        )

        order.mollie_payment_link_id = payment_link["id"]
        order.payment_link_url = payment_link["_links"]["paymentLink"]["href"]
        # audit: geen gebruikersactie - sub-stap van order-create; de actie logt
        # in de view (COMMIT_4) en de statustransitie in de webhook (COMMIT_2).
        order.save(update_fields=["mollie_payment_link_id", "payment_link_url", "updated_at"])

        logger.info(
            "order_payment_link_created",
            extra={"order_number": order.order_number, "payment_link_id": payment_link["id"]},
        )
        return order.payment_link_url

    except Exception:
        logger.exception("order_payment_link_failed", extra={"order_number": order.order_number})
        return None
