"""Accounting sync dispatcher — fire-and-forget sync naar boekhoudpakket.

Dubbele gate:
1. tenant.accounting_enabled (MadeFlow feature gate)
2. config.is_active (bakker heeft sync aanstaan)
Beide moeten True zijn voor sync.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.models import FAILED_SYNC_STATUSES, AccountingConfig, AccountingSyncLog
from orders.models.accounting import DailyRevenue, DailyRevenueDocumentType
from orders.services.accounting_connection_notice import counts_as_attempt
from orders.services.accounting_reconnect_gap import late_self_book, waits_for_choice
from orders.services.accounting_scope import (
    OUT_OF_SCOPE,
    SELF_BOOKED,
    in_other_package,
    in_scope,
    mark_out_of_scope,
)
from orders.services.providers.registry import provider_for, uses_contract

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice

logger = logging.getLogger(__name__)


def _notify_sync_alert(tenant: Tenant) -> None:
    """Werk de in-app sync-fout-melding bij voor deze tenant.

    Fire-and-forget: een fout in de alert-laag mag het sync-pad nooit laten
    klappen, dus elke exception wordt geslikt en gelogd.
    """
    try:
        from alerts.services import AlertService

        AlertService.create_or_update_sync_alert(tenant)
    except Exception:
        logger.exception("accounting_sync_alert_failed")


def _notify_daily_revenue_sync_alert(tenant: Tenant) -> None:
    """Werk de in-app dagomzet-sync-fout-melding bij voor deze tenant.

    Fire-and-forget: een fout in de alert-laag mag het sync-pad nooit laten
    klappen, dus elke exception wordt geslikt en gelogd.
    """
    try:
        from alerts.services import AlertService

        AlertService.create_or_update_daily_revenue_sync_alert(tenant)
    except Exception:
        logger.exception("daily_revenue_sync_alert_failed")


def get_accounting_config(tenant: Tenant) -> AccountingConfig | None:
    """Haal accounting config op voor tenant.

    Returns None als:
    - tenant.accounting_enabled is False (MadeFlow feature gate)
    - AccountingConfig bestaat niet
    - config.is_active is False (bakker heeft sync uitgeschakeld)
    """
    if not tenant.accounting_enabled:
        return None
    try:
        config = tenant.accounting_config
        return config if config.is_active else None
    except AccountingConfig.DoesNotExist:
        return None


def _resume_open_booking_if_needed(invoice: Invoice, config: AccountingConfig) -> None:
    """Hervat de Moneybird 'open'-boeking voor een al-aangemaakte factuur.

    Alleen voor Moneybird met auto-boeken aan én een factuur die op ``failed``
    (of ``failed_permanent``) staat terwijl haar ``external_id`` al gevuld is: dat is
    precies de toestand waarin de factuur wél in Moneybird staat maar de open-stap
    eerder faalde (typisch een read-after-write-404 direct na aanmaken). Pusht nooit
    opnieuw (dup-preventie); roept alleen ``ensure_invoice_open`` aan en trekt bij
    succes de status recht. Een fout hier valt in de error-afhandeling van de caller.
    """
    if config.provider != "moneybird" or not config.auto_book_invoices:
        return
    if invoice.accounting_sync_status not in FAILED_SYNC_STATUSES:
        return

    from orders.services.providers.moneybird import ensure_invoice_open

    ensure_invoice_open(config, invoice.accounting_external_id)
    invoice.mark_synced(invoice.accounting_external_id)
    AccountingSyncLog.objects.create(invoice=invoice, status="synced", provider=config.provider)
    # Succes kan de laatste openstaande fout zijn: melding herberekenen/opruimen.
    _notify_sync_alert(invoice.tenant)


def _nothing_to_book(export: dict[str, Any]) -> bool:
    """Totaal nul en geen enkel bedrag ongelijk aan nul in betalingen en btw-opbouw.

    Een dag met een totaal maar zonder opbouw is geen "niets te boeken" maar een fout in de
    gegevens; die gaat door naar de boeking en faalt daar zichtbaar.
    """
    amounts = [export.get("total_incl_vat")]
    amounts += [p.get("amount") for p in export.get("payment_breakdown") or []]
    for row in export.get("vat_breakdown") or []:
        amounts += [row.get("base"), row.get("amount")]
    return all(Decimal(str(a or "0")) == 0 for a in amounts)


def _keep_waiting(invoice: Invoice) -> None:
    """Zet een factuur die op de inrichting wacht op 'pending', zodat hij later meekomt.

    Een factuur begint op 'skipped' en wordt bij de standaardfrequentie alleen direct na
    versturen geboekt. Zonder deze stap zou hij na het afmaken van de inrichting nooit meer
    worden opgepakt.
    """
    if invoice.accounting_sync_status == "skipped":
        invoice.accounting_sync_status = "pending"
        invoice.save(update_fields=["accounting_sync_status", "updated_at"])


def _outside_this_package(invoice: Invoice, config: AccountingConfig) -> bool:
    """Voor de startdatum, of een creditnota op een factuur in een ander pakket.

    Hoort niet in deze koppeling. Geen fout, wel zichtbaar op de controlepagina.
    """
    if not in_scope(config, invoice.invoice_date):
        return True
    original = invoice.credit_for
    if original is None:
        return False
    # Een creditnota volgt zijn origineel: staat dat in een ander pakket of viel het zelf buiten
    # deze koppeling (voor de startdatum), dan hoort de creditnota hier ook niet.
    return (
        in_other_package(original, config)
        or original.accounting_sync_status == OUT_OF_SCOPE
        or not in_scope(config, original.invoice_date)
    )


def _push_invoice_via_contract(
    config: AccountingConfig, export: dict[str, Any], is_credit: bool, original_ext_id: str
) -> str | None:
    """Boek via de afspraak per pakket (ADR-0022). None = nog niet ingericht, niets gedaan."""
    provider = provider_for(config)
    if _setup_incomplete(config, provider.setup_missing(config)):
        return None
    if not provider.capabilities.invoices:
        # Het pakket boekt (nog) geen facturen: de factuur blijft wachten, er gaat niets heen.
        return None
    if is_credit:
        return provider.push_credit_note(config, export, original_ext_id)
    return provider.push_invoice(config, export)


def _setup_incomplete(config: AccountingConfig, missing: list[str]) -> bool:
    """Onvolledig ingericht is niets boeken: geen poging, geen fout op het record.

    Het record blijft wachten; de koppeling toont wat er ontbreekt. Zo loopt de pogingenteller
    niet vol terwijl de eigenaar nog aan het inrichten is.
    """
    if not missing:
        return False
    message = f"MadeFlow boekt nog niets in {config.get_provider_display()}. {missing[0]}"
    if config.last_error != message:
        config.last_error = message
        config.save(update_fields=["last_error", "updated_at"])
    return True


def _mark_config_synced(config: AccountingConfig) -> None:
    """Leg vast wanneer deze koppeling voor het laatst iets succesvol boekte.

    Voedt de "laatste sync"-regel op de boekhoud-koppelkaart. Zonder deze schrijver
    bleef het veld leeg terwijl er dagelijks gesynchroniseerd werd, en beweerde het
    scherm dus dat de koppeling stil lag (prod-bevinding 26-07-2026).
    """
    config.last_sync_at = timezone.now()
    config.save(update_fields=["last_sync_at", "updated_at"])


def sync_or_queue_invoice(invoice: Invoice) -> None:
    """Zet een factuur naar de boekhouding volgens de sync-frequentie van de bakker.

    ``per_invoice``: direct syncen; andere frequentie: op ``pending`` voor de
    achtergrondtaak; ``off`` of geen koppeling: niets. Fire-and-forget, zoals
    ``sync_invoice``. Gebruikt voor een creditfactuur, die anders alleen na een
    geslaagde creditmail in de boekhouding kwam.
    """
    from orders.models import Invoice as InvoiceModel

    try:
        config = get_accounting_config(invoice.tenant)
        if config and config.sync_frequency == "per_invoice":
            sync_invoice(invoice)
        elif config and config.sync_frequency != "off":
            # audit: geen gebruikersactie - boekhoud-sync volgt het aanmaken van de factuur
            InvoiceModel.objects.filter(
                tenant_id=invoice.tenant_id, pk=invoice.pk, accounting_external_id=""
            ).exclude(accounting_sync_status=SELF_BOOKED).update(accounting_sync_status="pending")
    except Exception:
        logger.exception("accounting_sync_or_queue_failed")


def is_self_booked(record: Any) -> bool:
    """Staat dit record in de database op "zelf boeken"? Niet het object: dat kan oud zijn."""
    return bool(
        type(record)
        .objects.filter(
            pk=record.pk, tenant_id=record.tenant_id, accounting_sync_status=SELF_BOOKED
        )
        .exists()
    )


def sync_invoice(invoice: Invoice) -> None:
    """Fire-and-forget sync naar boekhoudpakket.

    Vangt alle exceptions intern — faalt nooit buiten eigen scope.
    Idempotent: een al-gesyncte factuur wordt overgeslagen; een al-aangemaakte maar
    niet-opengeboekte factuur (failed + external_id) hervat alleen de open-stap.
    """
    config = None
    if invoice.via_dagomzet:
        return  # kopiebon: de verkoop staat al in de dagomzet (omzet één keer)
    try:
        config = get_accounting_config(invoice.tenant)
        if not config:
            return
        if is_self_booked(invoice):
            return  # ontkoppeld vóór hij geboekt was: de bakker boekt hem zelf (COMMIT_6d)
        if invoice.credit_for is not None and is_self_booked(invoice.credit_for):
            # Een creditnota volgt zijn origineel: boekt de bakker dat zelf, dan ook deze (6f).
            type(invoice).objects.filter(tenant_id=invoice.tenant_id, pk=invoice.pk).update(
                accounting_sync_status=SELF_BOOKED
            )
            return
        if invoice.accounting_external_id:
            # Al aangemaakt in Moneybird -> nooit opnieuw pushen (voorkomt een dubbele
            # factuur). Maar als de 'open'-boekstap eerder faalde (external_id gezet,
            # status failed), hervat alleen die stap: zo geneest een retry een factuur
            # die door een read-after-write-hik bij Moneybird bleef hangen.
            _resume_open_booking_if_needed(invoice, config)
            return

        if _outside_this_package(invoice, config):
            mark_out_of_scope(invoice)
            return

        export = invoice.to_export_dict()
        is_credit = export.get("is_credit_note", False)
        original_ext_id = ""
        if is_credit and invoice.credit_for:
            original_ext_id = invoice.credit_for.accounting_external_id
        ext_id: str

        if config.provider == "moneybird":
            if is_credit:
                from orders.services.providers.moneybird import push_credit_note

                ext_id = push_credit_note(config, export, original_ext_id)
            else:
                from orders.services.providers.moneybird import push_invoice

                ext_id = push_invoice(config, export)
        elif uses_contract(config.provider):
            pushed = _push_invoice_via_contract(config, export, is_credit, original_ext_id)
            if pushed is None:
                _keep_waiting(invoice)
                return
            ext_id = pushed
        else:
            logger.warning(
                "accounting_unknown_provider",
                extra={"provider": config.provider, "tenant": invoice.tenant.name},
            )
            return

        invoice.mark_synced(ext_id, provider=config.provider)
        if config.provider == "moneybird":
            from orders.services.accounting_sent_vat import invoice_sent_vat, record_sent_vat

            record_sent_vat(invoice, invoice_sent_vat, config, export)
        # external_id is nu opgeslagen (dedup-veilig); pas daarna open boeken, zodat een
        # mislukte open-stap geen dubbele factuur veroorzaakt bij een retry. Alleen Moneybird
        # kan "open" geboekt worden; de toggle bepaalt of de bakker dat aan MadeFlow overlaat.
        if config.provider == "moneybird" and config.auto_book_invoices:
            from orders.services.providers.moneybird import ensure_invoice_open

            ensure_invoice_open(config, ext_id)
        AccountingSyncLog.objects.create(invoice=invoice, status="synced", provider=config.provider)
        _mark_config_synced(config)
        # Succes kan de laatste openstaande fout zijn: melding herberekenen/opruimen.
        _notify_sync_alert(invoice.tenant)
    except AccountingSyncError as e:
        invoice.mark_sync_failed(count=counts_as_attempt(e))
        AccountingSyncLog.objects.create(
            invoice=invoice,
            status="failed",
            error_message=str(e),
            provider=getattr(config, "provider", "unknown"),
        )
        logger.warning(
            "accounting_sync_failed",
            extra={"invoice": invoice.invoice_number, "error": str(e)},
        )
        # Directe in-app melding, niet pas na de nachtelijke cron.
        _notify_sync_alert(invoice.tenant)
    except requests.RequestException as e:
        # Netwerkfout (timeout/connectie): markeer failed i.p.v. stil op pending.
        invoice.mark_sync_failed()
        AccountingSyncLog.objects.create(
            invoice=invoice,
            status="failed",
            error_message=str(e),
            provider=getattr(config, "provider", "unknown"),
        )
        logger.warning(
            "accounting_sync_network_error",
            extra={"invoice": invoice.invoice_number, "error": str(e)},
        )
        _notify_sync_alert(invoice.tenant)
    except Exception:
        # Onverwachte fout (programmeerfout): nooit meer stil; markeer failed + meld.
        invoice.mark_sync_failed()
        AccountingSyncLog.objects.create(
            invoice=invoice,
            status="failed",
            error_message="Onverwachte fout",
            provider=getattr(config, "provider", "unknown"),
        )
        logger.exception("accounting_sync_unexpected_error")
        _notify_sync_alert(invoice.tenant)


def _validate_ledger_mapping(config: AccountingConfig) -> None:
    """Check of ledger mapping aanwezig is voor providers die het nodig hebben.

    Pakketten op de afspraak (ADR-0022) hebben een eigen inrichtkaart; daar bewaakt de poort
    "onvolledig is niets boeken" dit.
    """
    if config.provider == "moneybird":
        mapping = (config.credentials or {}).get("ledger_accounts_mapping", {})
        if not mapping:
            raise AccountingSyncError(
                f"Grootboekrekening-mapping ontbreekt voor {config.provider}. "
                f"Stel ledger_category in op je productcategorieen, "
                f"of koppel {config.provider} opnieuw."
            )


# Vanaf deze boekdatum gaat de Moneybird-dagomzet als externe verkoopfactuur in plaats
# van als memoriaal (besluit 27 sep 2026, ADR-0014). Alleen de feature-server mag
# via de setting een eerdere datum zetten voor de E2E; prod zet die setting nooit.
EXTERNAL_INVOICE_CUTOVER = date(2026, 10, 1)


def external_invoice_cutover() -> date:
    """De cutover-datum, met de feature-server-override uit de settings."""
    value = getattr(settings, "MONEYBIRD_EXTERNAL_INVOICE_CUTOVER", None)
    return value if isinstance(value, date) else EXTERNAL_INVOICE_CUTOVER


def daily_revenue_document_type(daily_revenue: DailyRevenue, provider: str) -> str:
    """Welk documenttype een dagomzet-record in de boekhouding wordt.

    Externe verkoopfactuur alleen voor Moneybird en een boekdatum op of na de cutover
    (een correctie telt met haar eigen boekdatum); anders memoriaal. Eén plek, zodat de
    push, de retry en de drift dezelfde keuze maken.
    """
    from orders.services.contant_teruggave import is_verschuiving

    if (
        provider == "moneybird"
        # Geen omzet, dus geen factuur: een verschuiving tussen betaalwijzen is een memoriaal.
        and not is_verschuiving(daily_revenue)
        and daily_revenue.effective_booking_date >= external_invoice_cutover()
    ):
        return DailyRevenueDocumentType.EXTERNAL_INVOICE
    return DailyRevenueDocumentType.JOURNAL


def _record_list_entry(daily_revenue: DailyRevenue) -> None:
    """Leg de dagomzet vast in de boekingenlijst (ADR-0021, regel 3), in een eigen savepoint.

    Een fout hier wordt gelogd en houdt het versturen niet tegen: geen van de pakketten
    verstuurt nu vanaf de lijst. Het vangnet in de nachtketen probeert het opnieuw en de
    nachtelijke melding noemt wat blijft falen.
    """
    from orders.services.accounting_entries import ERROR, record_entry

    try:
        with transaction.atomic():
            result = record_entry(daily_revenue)
    except Exception:
        logger.exception("accounting_list_record_failed", extra={"source": daily_revenue.pk})
        return
    if result.outcome == ERROR:
        logger.error(
            "accounting_list_record_error",
            extra={"source": daily_revenue.pk, "reason": result.reason},
        )


def sends_from_list(config: AccountingConfig | None) -> bool:
    """Verstuurt dit pakket de dagomzet vanaf de boekingenlijst (ADR-0021 regel 4)?"""
    return bool(
        config is not None
        and uses_contract(config.provider)
        and provider_for(config).capabilities.daily_revenue_from_list
    )


def _deliver_from_list(
    daily_revenue: DailyRevenue, config: AccountingConfig, origin: str, actor: Any
) -> bool:
    """Eén poging via de verzenddeur. Geeft nooit op: geen ``mark_sync_failed``, ook niet bij
    een onverwachte fout; dan blijft de regel staan en probeert de volgende run het opnieuw.

    Geeft terug of de aanroeper zijn run moet stoppen (de rem, of het pakket weigert de toegang).
    """
    from orders.services import accounting_delivery_state as state
    from orders.services.accounting_delivery import deliver_daily_revenue

    try:
        result = deliver_daily_revenue(
            daily_revenue, config, provider_for(config), origin=origin, actor=actor
        )
    except Exception:
        logger.exception(
            "accounting_delivery_unexpected", extra={"daily_revenue": str(daily_revenue)}
        )
        return False
    if result.outcome == state.ARRIVED:
        _mark_config_synced(config)
    elif result.outcome in (state.REFUSED, state.FAILED, state.UNKNOWN):
        logger.warning(
            "accounting_delivery_not_arrived",
            extra={"daily_revenue": str(daily_revenue), "outcome": result.outcome},
        )
        _notify_daily_revenue_sync_alert(daily_revenue.tenant)
    elif result.outcome == state.NOT_STARTED:
        logger.warning(
            "accounting_delivery_not_started",
            extra={"daily_revenue": str(daily_revenue), "reason": result.reason},
        )
    return result.stop_run


def sync_daily_revenue(
    daily_revenue: DailyRevenue, *, origin: str = "night_run", actor: Any = None
) -> bool:
    """Sync dagomzet-boeking naar boekhoudpakket. ``True``: stop de run (alleen het lijstpad).

    Zelfde patroon als sync_invoice():
    - Dubbele gate: tenant.accounting_enabled + config.is_active
    - Idempotent: skip als external_id al gevuld
    - Provider dispatch
    - AccountingSyncLog met record_type="daily_revenue"
    - Error handling + sync_attempts
    """
    config = get_accounting_config(daily_revenue.tenant)
    if sends_from_list(config):
        # De oude tak hieronder staat voor dit pakket uit; er lopen geen twee paden naast elkaar.
        assert config is not None  # noqa: S101
        return _deliver_from_list(daily_revenue, config, origin, actor)
    _sync_old_branch(daily_revenue)
    return False


def _legacy_revenue_sender(
    config: AccountingConfig,
    daily_revenue: DailyRevenue,
    export: dict[str, Any],
    document_type: str,
) -> Callable[[AccountingConfig, dict[str, Any]], str] | None:
    """Kies de verzendfunctie onder het rijslot. De externe aanroep volgt na de commit."""
    if uses_contract(config.provider):
        provider = provider_for(config)
        if _setup_incomplete(config, provider.setup_missing(config)):
            return None
        if _nothing_to_book(export):
            mark_out_of_scope(daily_revenue)
            return None
        return provider.push_daily_revenue
    if config.provider != "moneybird":
        logger.warning(
            "accounting_unknown_provider",
            extra={"provider": config.provider, "tenant": daily_revenue.tenant.name},
        )
        return None

    if document_type == DailyRevenueDocumentType.EXTERNAL_INVOICE:
        from orders.services.providers.moneybird_daily_revenue import push_daily_revenue_external

        return push_daily_revenue_external

    from orders.services.contant_teruggave import is_verschuiving

    if is_verschuiving(daily_revenue):
        from orders.services.providers.moneybird_verschuiving import push_verschuiving

        return push_verschuiving

    from orders.services.providers.moneybird import push_daily_revenue

    return push_daily_revenue


def _sync_old_branch(daily_revenue: DailyRevenue) -> None:
    """De oude verzendtak: alles wat niet vanaf de boekingenlijst verstuurt."""
    config: AccountingConfig | None = None
    poging = AccountingSyncLog(
        daily_revenue=daily_revenue, record_type="daily_revenue", status="pending"
    )
    try:
        config = get_accounting_config(daily_revenue.tenant)
        if not config:
            return
        poging.provider = config.provider
        # Neem de actuele bedragen en registreer de poging vóór de externe aanroep.
        # Verwijderen gebruikt hetzelfde rijslot en ziet daarna deze poging.
        with transaction.atomic():
            try:
                daily_revenue.refresh_from_db(
                    from_queryset=DailyRevenue.objects.filter(
                        tenant_id=daily_revenue.tenant_id
                    ).select_for_update()
                )
            except DailyRevenue.DoesNotExist:
                return
            if daily_revenue.accounting_external_id:
                return  # al gesyncet
            if is_self_booked(daily_revenue):
                return  # ontkoppeld vóór hij geboekt was: de bakker boekt hem zelf (COMMIT_6d)
            if waits_for_choice(config, daily_revenue) or late_self_book(config, daily_revenue):
                return  # dag van tussendoor: wacht op de bakker, of hij boekt hem zelf (6k, 6l)
            if not in_scope(config, daily_revenue.effective_booking_date):
                mark_out_of_scope(daily_revenue)
                return

            _validate_ledger_mapping(config)

            export = daily_revenue.to_export_dict()
            document_type = daily_revenue_document_type(daily_revenue, config.provider)

            if document_type == DailyRevenueDocumentType.EXTERNAL_INVOICE:
                from orders.services.daily_revenue_correction import (
                    fill_missing_ledger_vat_breakdown,
                )

                # Records van vóór het ledger-veld eerst aanvullen (alleen niet-geboekt).
                if fill_missing_ledger_vat_breakdown(daily_revenue):
                    export = daily_revenue.to_export_dict()

            # De boekingenlijst schrijft mee, vlak vóór het versturen en na het aanvullen.
            _record_list_entry(daily_revenue)

            send = _legacy_revenue_sender(config, daily_revenue, export, document_type)
            if send is None:
                return
            poging.save()

        ext_id = send(config, export)
        daily_revenue.mark_synced(ext_id, document_type=document_type, provider=config.provider)
        poging.status = "synced"
        poging.save(update_fields=["status"])
        _mark_config_synced(config)
        if document_type == DailyRevenueDocumentType.EXTERNAL_INVOICE:
            from orders.services.accounting_sent_vat import (
                daily_revenue_sent_vat,
                record_sent_vat,
            )

            record_sent_vat(daily_revenue, daily_revenue_sent_vat, config, export)
            # Betalingen op een eigen spoor: een betaalfout raakt de sync-status niet.
            from orders.services.daily_revenue_payment_sync import sync_daily_revenue_payments

            sync_daily_revenue_payments(daily_revenue)
    except AccountingSyncError as e:
        daily_revenue.mark_sync_failed(count=counts_as_attempt(e))
        poging.status = "failed"
        poging.error_message = str(e)
        poging.save()
        logger.warning(
            "daily_revenue_sync_failed",
            extra={"daily_revenue": str(daily_revenue), "error": str(e)},
        )
        # Belletje-gat dicht: ook een gewone boekfout zet nu direct het belletje.
        _notify_daily_revenue_sync_alert(daily_revenue.tenant)
    except requests.RequestException as e:
        # Netwerkfout (timeout/connectie): markeer failed i.p.v. stil op pending.
        daily_revenue.mark_sync_failed()
        poging.status = "failed"
        poging.error_message = str(e)
        poging.save()
        logger.warning(
            "daily_revenue_sync_network_error",
            extra={"daily_revenue": str(daily_revenue), "error": str(e)},
        )
        _notify_daily_revenue_sync_alert(daily_revenue.tenant)
    except Exception:
        # Onverwachte fout (programmeerfout): nooit meer stil; markeer failed + meld.
        daily_revenue.mark_sync_failed()
        poging.status = "failed"
        poging.error_message = "Onverwachte fout"
        poging.save()
        logger.exception("daily_revenue_sync_unexpected_error")
        _notify_daily_revenue_sync_alert(daily_revenue.tenant)


def retry_failed_syncs(tenant: Tenant) -> dict[str, int]:
    """Retry alle gefaalde syncs voor een tenant. Returns stats.

    Checkt accounting_enabled — als MadeFlow de feature heeft uitgezet,
    worden failed syncs niet opnieuw geprobeerd.
    """
    from orders.models import Invoice

    if not tenant.accounting_enabled:
        return {"retried": 0, "succeeded": 0, "failed": 0}

    failed = Invoice.objects.filter(tenant=tenant, accounting_sync_status="failed")
    stats = {"retried": 0, "succeeded": 0, "failed": 0}

    for invoice in failed:
        stats["retried"] += 1
        sync_invoice(invoice)
        invoice.refresh_from_db(fields=["accounting_sync_status"])
        if invoice.accounting_sync_status == "synced":
            stats["succeeded"] += 1
        else:
            stats["failed"] += 1

    # Betaling-registratie-spoor (los van de factuur-sync hierboven): retry gefaalde
    # payment-registraties. mark_payment_failed zet na 5 pogingen failed_permanent,
    # dus die worden hier niet meer opnieuw geprobeerd.
    from orders.services.accounting_payment_sync import sync_invoice_payment

    failed_payments = Invoice.objects.filter(tenant=tenant, accounting_payment_status="failed")
    for invoice in failed_payments:
        stats["retried"] += 1
        sync_invoice_payment(invoice)
        invoice.refresh_from_db(fields=["accounting_payment_status"])
        if invoice.accounting_payment_status == "synced":
            stats["succeeded"] += 1
        else:
            stats["failed"] += 1

    return stats
