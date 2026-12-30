"""BTC/EUR-koers van de eigen BTCPay-store van een tenant, voor de sats-actiekorting.

Fail-closed (plan actiecode-korting, besluit 10): elke fout of twijfel geeft ``None``,
nooit een vaste reservekoers of een andere bron. Een geldige koers is per tenant 60 s
gecachet; een mislukking 10 s, zodat een zieke node niet elke quote 3 s vertraagt.

Het openbare endpoint ``GET /api/rates?storeId=..&currencyPairs=BTC_EUR`` volgt de
koersbron van de store, vraagt geen extra recht op de sleutel en antwoordt met een lijst
``[{"currencyPair", "rate", ...}]``. Elke HTTP-fout of rare vorm geeft ``None`` (de code
wordt dan met een melding geweigerd). De koers gaat op 8 decimalen
(``pricing.vat.btc_eur_rate``), de precisie waarin de verzilvering hem bewaart.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from core.logging import get_logger
from payments.services_btcpay import BtcpayError, BtcpayService
from pricing.vat import btc_eur_rate

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

CURRENCY_PAIR = "BTC_EUR"
_TIMEOUT = 3
_RATE_TTL = 60
_FAILURE_TTL = 10
_FAILED = "failed"
#: Bovengrens als zinnigheidscheck: een koers daarboven is een kapotte of gemanipuleerde bron.
_MAX_RATE = Decimal("100000000")


def _cache_key(tenant_pk: int) -> str:
    return f"btcpay_rate:{tenant_pk}"


def _parse_rate(data: Any) -> Decimal | None:
    """De BTC/EUR-koers uit de respons, of ``None`` als er iets niet klopt."""
    if not isinstance(data, list):
        return None
    for item in data:
        if not isinstance(item, dict) or item.get("currencyPair") != CURRENCY_PAIR:
            continue
        if item.get("errors"):
            return None
        try:
            rate = Decimal(str(item.get("rate")))
        except (InvalidOperation, ValueError):
            return None
        if not rate.is_finite() or rate <= 0 or rate >= _MAX_RATE:
            return None
        return btc_eur_rate(rate)
    return None


def _fetch_rate(tenant: Tenant) -> tuple[Decimal | None, str]:
    """Haal de koers op; geeft (koers, reden bij mislukking)."""
    try:
        service = BtcpayService(tenant)
    except (ImproperlyConfigured, BtcpayError):
        return None, "not_configured"
    try:
        data = service.store_rates(CURRENCY_PAIR, timeout=_TIMEOUT)
    except BtcpayError:
        return None, "request_failed"
    except ValueError:  # geen geldige JSON
        return None, "unparsable"
    rate = _parse_rate(data)
    return rate, "" if rate is not None else "invalid_rate"


def eur_rate(tenant: Tenant) -> Decimal | None:
    """Euro per bitcoin voor deze tenant, of ``None`` (fail-closed)."""
    # audit: geen gebruikersactie - koers lezen
    key = _cache_key(tenant.pk)
    cached = cache.get(key)
    if cached == _FAILED:
        return None
    if cached is not None:
        return Decimal(cached)
    rate, reason = _fetch_rate(tenant)
    if rate is None:
        if reason != "not_configured":
            logger.warning("btcpay_rate_failed", tenant=tenant.pk, reason=reason)
        cache.set(key, _FAILED, _FAILURE_TTL)
        return None
    cache.set(key, str(rate), _RATE_TTL)
    return rate
