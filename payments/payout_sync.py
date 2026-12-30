"""Mollie-payout ophaal-service (Blok B): settlements spiegelen in ``MolliePayout``.

Read-only richting Mollie (uitsluitend GET's). Gebruikt het per-tenant
organization access token (``set_access_token``), NIET de betaal-key
(``set_api_key``) - die werkt niet voor de Settlements API (zie COMMIT_4 in
``docs/features/reconciliatie.md``). Classificatie en aansluiting (sluit /
bijzonderheden / onverklaard) volgen in COMMIT_7. Idempotent en herdraaibaar:
upsert op ``(tenant, settlement_id)``, status volgt mee bij een latere run.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from mollie.api.client import Client as MollieClient

from core.logging import get_logger
from payments.models import MolliePayout, Payment, TenantPaymentSettings
from payments.mollie_oauth import MollieOAuthError, get_valid_mollie_client, is_mollie_connected
from payments.payout_invoice_match import match_invoice_payment

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


@dataclass(frozen=True)
class PayoutSyncResult:
    """Samenvatting van één payout-sync-run voor een tenant."""

    tenant_id: int
    skipped: bool = False
    skip_reason: str = ""
    synced: int = 0
    unmatched_payments: int = 0
    api_calls: int = 0


def _settlements_token(tenant: Tenant) -> str:
    """Het Mollie settlements-org-token van de tenant, of "" als niet gezet."""
    return (
        TenantPaymentSettings.objects.filter(tenant=tenant)
        .values_list("mollie_settlements_token", flat=True)
        .first()
        or ""
    )


def _amount_value(amount: Any) -> Decimal:
    """Lees de waarde uit een Mollie-amount (``{"value": "1.00", "currency": ...}``)."""
    if isinstance(amount, dict):
        return Decimal(str(amount.get("value", "0")))
    return Decimal("0.00")


def _parse_dt(value: Any) -> datetime | None:
    """Parse een Mollie ISO-8601-datetime naar een aware datetime, of None."""
    if not value:
        return None
    return parse_datetime(str(value))


def _extract_gross_cost(periods: Any) -> tuple[Decimal, Decimal]:
    """Sommeer bruto-omzet en kosten uit de geneste ``periods`` (jaar/maand)."""
    gross = Decimal("0.00")
    cost = Decimal("0.00")
    if not isinstance(periods, dict):
        return gross, cost
    for year in periods.values():
        if not isinstance(year, dict):
            continue
        for month in year.values():
            if not isinstance(month, dict):
                continue
            for revenue in month.get("revenue") or []:
                gross += _amount_value(revenue.get("amountGross"))
            for cost_line in month.get("costs") or []:
                cost += _amount_value(cost_line.get("amountGross"))
    return gross, cost


def _iter_paginated(paginated: Any) -> Iterator[Any]:
    """Loop alle pagina's van een Mollie-lijst af (``has_next``/``get_next``)."""
    page = paginated
    while page is not None:
        yield from page
        page = page.get_next() if page.has_next() else None


@dataclass(frozen=True)
class _MatchResult:
    """Uitkomst van het matchen van settlement-betalingen aan lokale records."""

    matched_days: dict[str, Any]
    unmatched_count: int
    matched_settlement: Decimal
    unmatched_settlement: Decimal
    matched_facturen: Decimal
    facturen: list[dict[str, str]]


def _match_payments(tenant: Tenant, settlement: Any) -> _MatchResult:
    """Match de settlement-betalingen aan lokale ``Payment``-records (orders + facturen).

    Scoping via ``order__tenant`` (Payment heeft geen directe tenant-FK); lege
    ``mollie_payment_id`` wordt overgeslagen. Een betaling zonder lokale order maar
    mét een betaalde factuur (omschrijving ``"Factuur <nr>"``, herkend door
    ``match_invoice_payment``) telt als ``matched_facturen`` en wordt per stuk
    (nummer + bedrag) bewaard - geen 'buiten-periode'-bijzonderheid meer. Wat we
    écht niet kennen telt nog steeds als 'buiten MadeFlow-periode' - geen fout.
    ``matched_days`` is de lokale per-dag-aggregatie voor het scherm; de
    ``*_settlement``-sommen (Mollie ``settlement_amount``) voeden de aansluiting.
    """
    matched: dict[str, Any] = {}
    unmatched = 0
    matched_settlement = Decimal("0.00")
    unmatched_settlement = Decimal("0.00")
    matched_facturen = Decimal("0.00")
    facturen: list[dict[str, str]] = []
    # bewust lineair: één pass over de settlement-betalingen, drie uitkomsten
    # (order / factuur / buiten-periode) die elk eigen accumulators bijwerken.
    for mollie_payment in _iter_paginated(settlement.payments.list()):
        mollie_id = getattr(mollie_payment, "id", "") or ""
        if not mollie_id:
            continue
        sett_amount = _amount_value(getattr(mollie_payment, "settlement_amount", None))
        payment = Payment.objects.filter(mollie_payment_id=mollie_id, order__tenant=tenant).first()
        if payment is None:
            # Geen lokale order-betaling -> misschien een factuur-betaling. De helper
            # short-circuit't niet-"Factuur"-omschrijvingen vóór de DB (geen N+1).
            omschrijving = str(getattr(mollie_payment, "description", "") or "")
            invoice = match_invoice_payment(omschrijving, sett_amount, tenant)
            if invoice is not None:
                matched_facturen += sett_amount
                facturen.append({"nummer": invoice.invoice_number, "bedrag": str(sett_amount)})
                continue
            unmatched += 1
            unmatched_settlement += sett_amount
            continue
        matched_settlement += sett_amount
        day = (payment.paid_at or payment.created_at).date().isoformat()
        bucket = matched.setdefault(day, {"amount": "0.00", "settlement": "0.00", "count": 0})
        # amount = wat MadeFlow voor die dag telt; settlement = wat in de uitbetaling
        # zit (voor het per-dag-vergelijk in het Uitbetalingen-detail, COMMIT_8).
        bucket["amount"] = str(Decimal(bucket["amount"]) + payment.amount)
        bucket["settlement"] = str(Decimal(bucket["settlement"]) + sett_amount)
        bucket["count"] += 1
    return _MatchResult(
        matched, unmatched, matched_settlement, unmatched_settlement, matched_facturen, facturen
    )


def _sum_settlement_amounts(resource: Any) -> Decimal:
    """Sommeer de ``settlement_amount`` van een Mollie-sub-resource (refunds/chargebacks).

    Mollie levert deze bedragen negatief (ze verlagen de uitbetaling), zodat ze in
    de aansluit-rekensom direct als aftrekpost meetellen.
    """
    total = Decimal("0.00")
    for item in _iter_paginated(resource.list()):
        total += _amount_value(getattr(item, "settlement_amount", None))
    return total


def _build_settlements_client(tenant: Tenant) -> MollieClient:
    """Geef een geauthenticeerde Mollie-client: OAuth eerst, plak-token als fallback.

    OAuth (``get_valid_mollie_client``, met native refresh) heeft voorrang; bij
    ontbrekende/ongeldige OAuth-config of -creds (``MollieOAuthError``) valt het
    terug op het plak-token. Raise ``MollieOAuthError`` als beide onbruikbaar zijn
    (geen werkende OAuth én leeg plak-token) i.p.v. een lege token door te geven:
    ``is_mollie_connected`` kan True zijn op enkel opgeslagen creds terwijl de live
    OAuth-config in deze run-context ontbreekt (bv. een cron zonder de
    ``MOLLIE_OAUTH_*``-env). De caller slaat de tenant dan netjes over.
    """
    try:
        return get_valid_mollie_client(tenant)
    except MollieOAuthError:
        pass  # geen geldige OAuth-koppeling -> probeer het plak-token
    plak_token = _settlements_token(tenant)
    if not plak_token:
        # Fail-closed: nooit ``set_access_token("")`` (harde RequestSetupError die
        # de hele tenant-run laat crashen). Een lege auth hoort de tenant over te
        # slaan, niet de sync te breken.
        raise MollieOAuthError(
            "Geen bruikbare Mollie-auth: OAuth-config/creds onbruikbaar en geen plak-token."
        )
    client = MollieClient()
    client.set_access_token(plak_token)
    return client


def sync_payouts_for_tenant(tenant: Tenant, *, dry_run: bool = False) -> PayoutSyncResult:
    """Haal de Mollie-settlements van een tenant op en spiegel ze in MolliePayout.

    Fail-closed: zonder koppeling (geen OAuth-creds én geen plak-token) wordt de
    tenant overgeslagen met melding en nul API-calls. ``is_mollie_connected`` is de
    gedeelde waarheid die bepaalt of er een koppeling is; de client komt via OAuth
    met plak-token-fallback. Read-only richting Mollie; idempotent (upsert op
    ``(tenant, settlement_id)``). ``dry_run`` haalt wél op en berekent, maar schrijft
    niets lokaal weg (voor de feature-server-verificatie). Een Mollie-API-fout
    propageert zodat de caller (command) per tenant kan isoleren. Tenant-gescoped:
    betalingen matchen via ``order__tenant``.
    """
    if not is_mollie_connected(tenant):
        return PayoutSyncResult(
            tenant_id=tenant.pk,
            skipped=True,
            skip_reason="Geen Mollie-koppeling (OAuth of plak-token); tenant overgeslagen.",
        )

    try:
        client = _build_settlements_client(tenant)
    except MollieOAuthError as exc:
        # Gekoppeld volgens ``is_mollie_connected``, maar de client is onbruikbaar
        # (bv. ontbrekende OAuth-config in deze run-context): netjes overslaan i.p.v.
        # de run laten crashen. Anomalie t.o.v. de gate -> luid loggen (Sentry).
        logger.warning(
            "mollie_payout_sync_auth_unusable",
            extra={"tenant": tenant.pk, "reason": str(exc)},
        )
        return PayoutSyncResult(
            tenant_id=tenant.pk,
            skipped=True,
            skip_reason=f"Mollie-auth onbruikbaar: {exc}",
        )

    synced = 0
    unmatched_total = 0
    api_calls = 1  # settlements.list
    for settlement in _iter_paginated(client.settlements.list()):
        gross, cost = _extract_gross_cost(getattr(settlement, "periods", None))
        match = _match_payments(tenant, settlement)
        refunds = _sum_settlement_amounts(settlement.refunds)
        chargebacks = _sum_settlement_amounts(settlement.chargebacks)
        api_calls += 3  # payments + refunds + chargebacks
        if not dry_run:
            MolliePayout.objects.update_or_create(
                tenant=tenant,
                settlement_id=settlement.id,
                defaults={
                    "status": settlement.status,
                    "settled_at": _parse_dt(getattr(settlement, "settled_at", None)),
                    "gross_amount": gross,
                    "cost_amount": cost,
                    "net_amount": _amount_value(getattr(settlement, "amount", None)),
                    "periods": {
                        "matched_days": match.matched_days,
                        "unmatched_payments": match.unmatched_count,
                        "reconciliation": {
                            "matched_settlement": str(match.matched_settlement),
                            "matched_facturen": str(match.matched_facturen),
                            "facturen": match.facturen,
                            "buiten_periode": str(match.unmatched_settlement),
                            "refunds": str(refunds),
                            "chargebacks": str(chargebacks),
                        },
                    },
                    "fetched_at": timezone.now(),
                },
            )
        synced += 1
        unmatched_total += match.unmatched_count

    if not dry_run:
        # De koppelkaart toont "laatste sync" uit dit veld. Werd het alleen bij het
        # koppelen gezet, dan bleef daar maanden een oude datum staan terwijl de
        # nachtrun gewoon liep (prod-bevinding 26-07-2026: kaart zei 13 juni,
        # de ophaal draaide die nacht nog).
        TenantPaymentSettings.objects.filter(tenant=tenant).update(
            mollie_oauth_last_sync_at=timezone.now()
        )

    logger.info(
        "mollie_payout_sync",
        extra={"tenant": tenant.pk, "synced": synced, "unmatched": unmatched_total},
    )
    return PayoutSyncResult(
        tenant_id=tenant.pk,
        synced=synced,
        unmatched_payments=unmatched_total,
        api_calls=api_calls,
    )
