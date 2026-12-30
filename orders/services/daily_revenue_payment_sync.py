"""Betalingen op de dagomzet als externe verkoopfactuur (ADR-0014, COMMIT_7).

Na de externe factuur komt per betaalmethode uit ``payment_breakdown`` een betaling, zodat
de factuur in Moneybird sluit en het geld op de juiste rekening staat:
- ``contant``/``pin``: het grootboek van het gekozen kasboek (``cash_financial_account_id``);
- ``bitcoin``: het grootboek van de bitcoin-wallet (``bitcoin_financial_account_id``);
- ``mollie``, ``cod`` en overige: grootboek Tussenrekening Mollie (mapping ``1300``),
  zelfde indeling als ``moneybird._debet_account_for_method``.

Eigen spoor naast de sync-status: het record is ``synced`` zodra de factuur bestaat (een
``failed`` record zou bij een na-komende order worden samengevoegd en omzet laten
verdwijnen). Contract: een betaling wordt nooit dubbel geregistreerd (id per methode
bewaard, en een bestaande betaling met dezelfde ``transaction_identifier`` wordt
overgenomen). Fail-closed: geen of een onbekende rekening = niets geboekt voor die dag,
status ``failed``, melding.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import requests
from django.db.models import Q

from core.constants import COUNTER_PAYMENT_METHODS
from core.exceptions import AccountingSyncError
from orders.models import AccountingSyncLog, DailyRevenue
from orders.models.accounting import DailyRevenueDocumentType

logger = logging.getLogger(__name__)

CASH_ACCOUNT_KEY = "cash_financial_account_id"
BITCOIN_ACCOUNT_KEY = "bitcoin_financial_account_id"


def _known_financial_account(credentials: dict[str, Any], key: str, label: str) -> str:
    """Een gekozen betaalrekening die nog in de rekeningenlijst van de koppeling staat."""
    chosen = str(credentials.get(key) or "")
    known = {str(a.get("id", "")) for a in credentials.get("financial_accounts", [])}
    if not chosen or chosen not in known:
        raise AccountingSyncError(
            f"Geen geldige {label} gekozen voor de dagomzet. Ga naar Instellingen > Boekhouding. "
            "Er is niets geboekt."
        )
    return chosen


def _ledger_of(config: Any, key: str, label: str) -> str:
    """Het grootboek van een gekozen kasboek/wallet; fail-closed als het er niet is."""
    return _ledger_for(
        config, _known_financial_account(config.credentials or {}, key, label), label
    )


def _ledger_for(config: Any, rekening: str, label: str) -> str:
    from orders.services.providers.moneybird import ledger_for_financial_account

    ledger = ledger_for_financial_account(config, rekening)
    if not ledger:
        raise AccountingSyncError(
            f"Geen grootboek gevonden bij de gekozen {label}. Kies hem opnieuw onder "
            "Instellingen > Boekhouding. Er is niets geboekt."
        )
    return ledger


KASLA_ACCOUNTS_KEY = "kasla_financial_accounts"  # per la een kasboek (PLAN_KASLADES COMMIT_5)


def _methode_sleutel(regel: dict[str, Any]) -> str:
    """De sleutel van een betaalregel: ``contant@<la>`` voor contant uit een andere la (PLAN_KASLADES)."""
    method = str(regel.get("method", ""))
    la = str(regel.get("kaslade") or "")
    return f"{method}@{la}" if la else method


def payment_target(config: Any, method: str) -> tuple[str, str]:
    """``(financial_account_id, ledger_account_id)`` voor een betaalmethode; precies één gevuld.

    ``contant@<la>``: het kasboek van die la uit de instellingen (``kasla_financial_accounts``). Zonder
    eigen keuze telt de la als de standaardla: de gewone kasrekening (PLAN_KASLADES COMMIT_5).
    Een eigen betaling per la blijft, zodat het kenmerk per la uniek is.
    """
    credentials = config.credentials or {}
    if "@" in method:
        method, la = method.split("@", 1)
        kasboek = str((credentials.get(KASLA_ACCOUNTS_KEY) or {}).get(la) or "")
        if kasboek:
            known = {str(a.get("id", "")) for a in credentials.get("financial_accounts", [])}
            if kasboek not in known:
                raise AccountingSyncError(
                    "Het kasboek van een kassalade staat niet meer in Moneybird. Kies het opnieuw "
                    "onder Instellingen > Boekhouding. Er is niets geboekt."
                )
            return "", _ledger_for(config, kasboek, "kasboek van de kassalade")
    if method in COUNTER_PAYMENT_METHODS:
        return "", _ledger_of(config, CASH_ACCOUNT_KEY, "kasboek")
    if method == "bitcoin":
        return "", _ledger_of(config, BITCOIN_ACCOUNT_KEY, "bitcoin-rekening")
    mapping = credentials.get("ledger_accounts_mapping") or {}
    ledger = str(mapping.get("1300") or mapping.get("debiteuren") or "")
    if not ledger:
        raise AccountingSyncError(
            "Geen tussenrekening (1300) gekoppeld voor online betalingen. Ga naar Instellingen > "
            "Boekhouding. Er is niets geboekt."
        )
    return "", ledger


def _register_payments(config: Any, daily_revenue: DailyRevenue) -> None:
    """Post de ontbrekende betalingen; bewaart elk id direct na succes."""
    from orders.services.providers.moneybird import _daily_revenue_reference
    from orders.services.providers.moneybird_daily_revenue import (
        get_external_invoice_payments,
        post_external_invoice_payment,
    )

    export = daily_revenue.to_export_dict()
    reference = _daily_revenue_reference(export)
    done = dict(daily_revenue.accounting_payment_external_ids or {})
    todo = [
        (_methode_sleutel(p), Decimal(str(p.get("amount", "0"))))
        for p in export.get("payment_breakdown", [])
        if Decimal(str(p.get("amount", "0"))) != 0 and _methode_sleutel(p) not in done
    ]
    targets = {method: payment_target(config, method) for method, _ in todo}  # fail-closed vooraf
    if not todo:
        return
    existing = get_external_invoice_payments(config, daily_revenue.accounting_external_id)
    for method, amount in todo:
        tid = f"{reference}-{method}"
        payment_id = existing.get(tid)
        if payment_id is None:
            financial_id, ledger_id = targets[method]
            payment_id = post_external_invoice_payment(
                config,
                daily_revenue.accounting_external_id,
                price=str(amount),
                payment_date=str(export["date"]),
                transaction_identifier=tid,
                financial_account_id=financial_id,
                ledger_account_id=ledger_id,
            )
        daily_revenue.record_payment_id(method, payment_id)


def sync_daily_revenue_payments(daily_revenue: DailyRevenue) -> None:
    """Registreer de betalingen op de externe dagomzet-factuur. Fire-and-forget.

    Gates: actieve Moneybird-koppeling, documenttype externe factuur, factuur-id bekend,
    betalingen nog niet klaar. Een fout zet de betaalstatus op ``failed`` (na 5 pogingen
    ``failed_permanent``), schrijft een sync-log en zet de melding; de sync-status van
    het record blijft ``synced``.
    """
    # audit: geen gebruikersactie - nachtelijke boekhoudsync
    from orders.services.accounting_sync import (
        _notify_daily_revenue_sync_alert,
        get_accounting_config,
    )

    if (
        daily_revenue.accounting_document_type != DailyRevenueDocumentType.EXTERNAL_INVOICE
        or not daily_revenue.accounting_external_id
        or daily_revenue.accounting_payment_status in ("synced", "failed_permanent")
    ):
        return
    config = get_accounting_config(daily_revenue.tenant)
    if not config or config.provider != "moneybird":
        return
    try:
        _register_payments(config, daily_revenue)
        daily_revenue.mark_payment_synced()
    # Fire-and-forget: elke fout zichtbaar maken (failed + log + melding), nooit stil.
    except Exception as exc:  # noqa: BLE001
        if not isinstance(exc, AccountingSyncError | requests.RequestException):
            logger.exception("daily_revenue_payment_sync_unexpected")
        from orders.services.accounting_connection_notice import counts_as_attempt

        daily_revenue.mark_payment_failed(count=counts_as_attempt(exc))
        AccountingSyncLog.objects.create(
            daily_revenue=daily_revenue,
            record_type="daily_revenue",
            status="failed",
            error_message=f"Betaling: {exc}",
            provider=config.provider,
        )
        logger.warning(
            "daily_revenue_payment_sync_failed",
            extra={"daily_revenue": str(daily_revenue), "error": str(exc)},
        )
        _notify_daily_revenue_sync_alert(daily_revenue.tenant)


def retry_daily_revenue_payments(tenant: Any, date_from: Any, date_to: Any) -> int:
    """Handmatige herkansing (knop "Sync naar boekhouding"): ook ``failed_permanent``.

    Zet de pogingenteller terug, probeert opnieuw en geeft het aantal dagen terug waarvan
    de betalingen daarna nog steeds niet klaar zijn. Alleen externe dagomzet-facturen van
    deze tenant in de gekozen periode.
    """
    # audit: geen gebruikersactie - herkansing binnen de bestaande sync-knop (die logt al)
    open_days = DailyRevenue.objects.filter(
        # Op boekdatum: een correctie van 3 okt voor een order van 28 sep hoort bij oktober.
        Q(booking_date__range=(date_from, date_to))
        | Q(booking_date__isnull=True, date__range=(date_from, date_to)),
        tenant=tenant,
        accounting_sync_status="synced",
        accounting_document_type=DailyRevenueDocumentType.EXTERNAL_INVOICE,
        accounting_payment_status__in=["pending", "failed", "failed_permanent"],
    )
    still_failing = 0
    for day in open_days:
        if day.accounting_payment_status == "failed_permanent":
            day.accounting_payment_attempts = 0
            day.accounting_payment_status = "failed"
            day.save(
                update_fields=[
                    "accounting_payment_attempts",
                    "accounting_payment_status",
                    "updated_at",
                ]
            )
        sync_daily_revenue_payments(day)
        day.refresh_from_db(fields=["accounting_payment_status"])
        if day.accounting_payment_status != "synced":
            still_failing += 1
    return still_failing
