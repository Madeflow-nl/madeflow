"""Betaling-registratie naar de boekhouding — los van het factuur-sync-spoor.

Registreert een betaalde factuur als betaald in Moneybird via `push_payment`.
Fire-and-forget en idempotent, in de stijl van `accounting_sync.sync_invoice`.

Twee betaalwijzen, elk met een eigen kenmerk:

**Mollie** (`tr_...`). Twee bronnen:
- Geval B: een al-betaalde webshop-order die naar factuur is omgezet — via de gekoppelde
  order en zijn betaalde Payment.
- Geval A: een e-mailfactuur met betaallink — via een rauwe Mollie-call op de betaallink.
Het kenmerk is puur het afletter-hulpmiddel: Moneybird koppelt de betaling aan de
Mollie-uitbetaling die op de bank binnenkomt.

**Bitcoin** (BTCPay-invoice-id). Er is geen bankuitbetaling om tegen af te letteren,
dus daar zou de debiteur openblijven. Daarom wordt de betaling geboekt op een door de
bakker gekozen tegenrekening (`credentials["bitcoin_financial_account_id"]`): de
privé-rekening als de klant rechtstreeks naar de privé-wallet betaalde, of een zakelijke
bitcoin-rekening (bv. Strike) waarvan een latere EUR-uitbetaling naar de bank door de
boekhouder wordt afgeletterd. Geen keuze = registratie zonder rekening: de debiteur
sluit dan niet vanzelf en de boekhouder wijst de rekening later toe.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

import requests
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.exceptions import AccountingSyncError
from orders.models import AccountingSyncLog
from orders.services.accounting_sync import get_accounting_config

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice

logger = logging.getLogger(__name__)


def _notify_payment_alert(tenant: Tenant) -> None:
    """Werk de in-app betaling-registratie-fout-melding bij voor deze tenant.

    Fire-and-forget: een fout in de alert-laag mag het sync-pad nooit laten
    klappen, dus elke exception wordt geslikt en gelogd.
    """
    try:
        from alerts.services import AlertService

        AlertService.create_or_update_payment_alert(tenant)
    except Exception:
        logger.exception("accounting_payment_alert_failed")


def books_invoice_payments(config: Any) -> bool:
    """Registreert dit pakket betalingen van facturen? Moneybird, en elk pakket op de afspraak
    dat het kan (``Capabilities.invoice_payments``, Exact sinds COMMIT_12b)."""
    from orders.services.providers.registry import provider_for, uses_contract

    if config.provider == "moneybird":
        return True
    return uses_contract(config.provider) and provider_for(config).capabilities.invoice_payments


def flag_payment_pending(invoice: Invoice) -> None:
    """Zet de payment-status op `pending` als het pakket van de tenant betalingen registreert.

    Aangeroepen op de betaald-triggers (webhook geval A, auto-factuur geval B, incasso,
    bitcoin, storno, terugbetaling). GEEN externe call: zet alleen de vlag (besluit B), het
    achtergrond-command doet het daadwerkelijke doorzetten. Geen actieve koppeling of een pakket
    zonder betalingen -> status blijft `skipped` (geen verwarrende melding).
    """
    if invoice.via_dagomzet:
        return  # kopiebon: het geld staat al in de dagomzet
    config = get_accounting_config(invoice.tenant)
    if config and books_invoice_payments(config):
        invoice.mark_payment_pending()


@dataclass(frozen=True)
class PaidCandidate:
    """Een betaalde betaling op een factuur: kenmerk, bedrag (``None``: onbekend) en moment."""

    ref: str
    group: str
    amount: Decimal | None = None
    paid_at: datetime | None = None


def _link_candidates(invoice: Invoice) -> list[PaidCandidate]:
    """Geval A: betaalde betalingen op de betaallink, via een rauwe Mollie-call.

    Tenant-isolatie: uitsluitend `invoice.tenant.mollie_api_key`, nooit een globale of
    andere tenant-key. Een mislukte call geeft niets (fail-closed: geen boeking).
    """
    plink_id = invoice.mollie_payment_link_id
    api_key = invoice.tenant.mollie_api_key
    if not plink_id or not api_key:
        return []

    from mollie.api.client import Client as MollieClient

    client = MollieClient()
    client.set_api_key(api_key)
    try:
        resp = client.perform_http_call("GET", f"payment-links/{plink_id}/payments")
        data = resp.json()
    except Exception:
        logger.warning(
            "accounting_payment_link_lookup_failed",
            extra={"invoice": invoice.invoice_number},
        )
        return []

    found = []
    for p in (data.get("_embedded") or {}).get("payments", []):
        if p.get("status") != "paid" or not p.get("id"):
            continue
        value = (p.get("amount") or {}).get("value")
        try:
            amount = Decimal(str(value)) if value is not None else None
        except InvalidOperation:
            amount = None
        paid_at = parse_datetime(str(p.get("paidAt") or "")) if p.get("paidAt") else None
        found.append(PaidCandidate(str(p["id"]), "mollie", amount, paid_at))
    return found


def mollie_candidates(invoice: Invoice, skip: frozenset[str] = frozenset()) -> list[PaidCandidate]:
    """Betaalde Mollie-betalingen op deze factuur, in volgorde van voorkeur, zonder ``skip``.

    Geval B eerst (gekoppelde betaalde order), dan geval C (incasso, nieuwste eerst), en
    alleen als die niets (meer) opleveren geval A (betaallink, kost een Mollie-call).
    ``skip`` zijn kenmerken die al gestorneerd zijn (COMMIT_12, keuze eigenaar 30 nov).
    """
    from orders.services.factuur_orders import betaling_hoort_bij, toegerekende_betalingen

    found: list[PaidCandidate] = []
    # Geval B: gekoppelde betaalde order -> mollie_payment_id. Een aanvullende factuur
    # krijgt alleen de bijbetalingen die haar toegerekend zijn (factuur_orders.py).
    if invoice.aanvulling_op_id is not None:
        betalingen = toegerekende_betalingen(invoice)
    else:
        betalingen = [
            p
            for order in invoice.orders.prefetch_related("payments").all()
            for p in order.payments.all()
            if betaling_hoort_bij(invoice, p)
        ]
    for payment in betalingen:
        if payment.status == "paid" and payment.mollie_payment_id:
            found.append(
                PaidCandidate(
                    str(payment.mollie_payment_id), "mollie", payment.amount, payment.paid_at
                )
            )

    # Geval C: automatische incasso. Die betaling hangt aan de FACTUUR
    # (order=None) en er is bewust geen betaallink gemaakt, dus geval A en B
    # vinden hem geen van beide. Zonder deze tak bleef een afgeschreven factuur
    # eeuwig op accounting_payment_status="pending" staan: het geld binnen, de
    # boekhouding open, en geen enkele melding (PLAN_HERHALING_INCASSO).
    incasso = (
        invoice.payments.filter(status="paid")
        .exclude(mollie_payment_id__isnull=True)
        .exclude(mollie_payment_id="")
        .order_by("-paid_at", "-id")
    )
    for payment in incasso:
        found.append(
            PaidCandidate(str(payment.mollie_payment_id), "mollie", payment.amount, payment.paid_at)
        )

    usable = [c for c in found if c.ref not in skip]
    if usable:
        return usable
    # Geval A: betaallink -> rauwe Mollie-call op de payment-link.
    return [c for c in _link_candidates(invoice) if c.ref not in skip]


def _get_mollie_transaction_id(invoice: Invoice) -> str:
    """Haal het Mollie transaction_identifier (`tr_...`) van een betaalde factuur.

    De eerste uit ``mollie_candidates`` (geval B, C, dan A).
    Returns "" als er niets te vinden is (fail-closed: caller doet dan geen API-call).
    """
    candidates = mollie_candidates(invoice)
    return candidates[0].ref if candidates else ""


def bitcoin_candidates(invoice: Invoice) -> list[PaidCandidate]:
    """Betaalde bitcoin-betalingen op DEZE factuur (de tenant volgt uit de factuur)."""
    return [
        PaidCandidate(str(p.btcpay_invoice_id), "bitcoin", p.amount, p.paid_at)
        for p in invoice.payments.all()
        if p.status == "paid" and p.method == "bitcoin" and p.btcpay_invoice_id
    ]


def _get_bitcoin_transaction_id(invoice: Invoice) -> str:
    """Haal het BTCPay-invoice-id van een met bitcoin betaalde factuur.

    Kijkt uitsluitend naar de betalingen die aan DEZE factuur hangen
    (`invoice.payments`), dus de tenant volgt automatisch uit de factuur en een
    betaling van een andere bakker kan hier nooit binnenkomen. Returnt "" als er
    geen betaalde bitcoin-betaling is; de caller valt dan terug op het
    Mollie-pad.
    """
    candidates = bitcoin_candidates(invoice)
    return candidates[0].ref if candidates else ""


def _get_bitcoin_financial_account_id(config: Any) -> str:
    """De gekozen tegenrekening voor bitcoin-betalingen, of "" als er geen is.

    Fail-closed vangnet (ADR-0002 regel 2): een id dat niet (meer) in de
    gecachete rekeningenlijst van de koppeling voorkomt wordt genegeerd in plaats
    van blind meegestuurd. Zo kan een rekening die in Moneybird is opgeheven of
    een handmatig in de database gezet nummer nooit een boeking op de verkeerde
    rekening veroorzaken; de betaling wordt dan zonder rekening geregistreerd.
    """
    creds = config.credentials or {}
    gekozen = str(creds.get("bitcoin_financial_account_id", "") or "")
    if not gekozen:
        return ""
    bekend = {str(a.get("id", "")) for a in creds.get("financial_accounts", [])}
    if gekozen not in bekend:
        logger.warning(
            "accounting_bitcoin_account_unknown",
            extra={"account_id": gekozen},
        )
        return ""
    return gekozen


def _push_credit_refund_payment(config: Any, credit_note: Invoice) -> None:
    """Registreer de Mollie-terugstorting van een creditfactuur als betaling in Moneybird.

    Negatief bedrag, het ``re_``-kenmerk van Mollie en grootboek Tussenrekening Mollie
    (mapping 1300), zodat Moneybird hem aflettert tegen de Mollie-uitbetaling. Alleen
    de Mollie-route: zelf overgemaakt gaat via de bank-afletting, net als handmatig
    betaald. Live geverifieerd op de testadministratie (5 okt 2026). Fouten gaan naar
    de aanroeper (``sync_invoice_payment`` boekt ze als failed met retry).
    """
    from django.db.models import Sum

    from orders.services.providers.moneybird import push_payment
    from payments.models import Refund

    refunds = credit_note.credit_refunds.filter(
        status=Refund.STATUS_REFUNDED, mollie_refund_id__isnull=False
    ).order_by("-updated_at")
    latest = refunds.first()
    if credit_note.refunded_at is None or latest is None:
        return  # handmatige route of nog niet terug: niets te registreren
    if not credit_note.accounting_external_id:
        return  # creditfactuur nog niet in Moneybird: blijft pending tot de factuur-sync
    if credit_note.accounting_payment_status == "synced":
        return  # idempotent
    total = refunds.aggregate(total=Sum("amount"))["total"]
    mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    external_id = push_payment(
        config,
        external_invoice_id=credit_note.accounting_external_id,
        transaction_identifier=str(latest.mollie_refund_id),
        price=f"{-total:.2f}",
        payment_date=timezone.localtime(credit_note.refunded_at).date().isoformat(),
        ledger_account_id=str(mapping.get("1300") or ""),
    )
    credit_note.mark_payment_synced(external_id)
    AccountingSyncLog.objects.create(invoice=credit_note, status="synced", provider=config.provider)


# Een factuur die zo staat komt nooit in dit pakket; haar ontvangsten dus ook niet.
_NOT_IN_PACKAGE = ("self_booked", "out_of_scope", "via_dagomzet")


def _receipt_payload(invoice: Invoice, receipt: Any) -> dict[str, Any]:
    return {
        "entry_number": receipt.entry_number,
        "kind": receipt.kind,
        "group": receipt.group,
        "amount": receipt.amount,
        "money_date": receipt.money_date,
        "source_ref": receipt.source_ref,
        "invoice_number": invoice.invoice_number,
        "is_credit_note": invoice.is_credit_note,
        "sales_entry_id": invoice.accounting_external_id,
    }


def _administration(config: Any) -> str:
    """De administratie van de koppeling (Exact: de divisie), voor het teruglezen."""
    return str((config.credentials or {}).get("division") or "")


def _book_receipt_once(config: Any, provider: Any, invoice: Invoice, receipt_id: int) -> Any:
    """Boek één ontvangst, met een slot op de rij: een tweede run die tegelijk loopt, slaat hem over.

    Zonder slot konden de betaalsync van het kwartier en een sync uit een webhook dezelfde
    ontvangst allebei boeken; SnelStart weigert een dubbel memoriaal-boekstuk niet (review
    boekhoudspiegel, 1 dec 2026). Is hij intussen al geboekt, dan ook niets. Het slot staat tijdens
    de aanroep naar het pakket; die duurt hooguit de timeout.
    """
    from django.db import transaction

    from orders.models import InvoiceReceipt

    with transaction.atomic():
        receipt = (
            InvoiceReceipt.objects.select_for_update(skip_locked=True)
            .filter(pk=receipt_id, tenant_id=invoice.tenant_id, booked_at__isnull=True)
            .first()
        )
        if receipt is None:
            return None
        external_id = provider.push_invoice_payment(config, _receipt_payload(invoice, receipt))
        receipt.mark_booked(external_id, administration=_administration(config))
    return receipt


def _sync_contract_receipts(config: Any, invoice: Invoice) -> None:
    """Ontvangsten van deze factuur naar een pakket op de afspraak (COMMIT_12b).

    Eerst vastleggen wat MadeFlow aan geld zag (``invoice_receipts``), dan elke nog niet
    geboekte ontvangst boeken. Staat de factuur zelf nog niet in dit pakket, dan wacht alles;
    hoort ze er nooit in (ander pakket, zelf boeken, buiten de koppeling), dan niets.
    Fouten gaan naar de aanroeper, die de factuur op mislukt zet en meldt.
    """
    from core.services.activity_log import log_activity
    from orders.services.invoice_receipts import record_receipts
    from orders.services.providers.registry import provider_for

    provider = provider_for(config)
    if not provider.capabilities.invoice_payments:
        return
    other_package = invoice.accounting_provider not in ("", config.provider)
    if other_package or invoice.accounting_sync_status in _NOT_IN_PACKAGE:
        if invoice.accounting_payment_status == "pending":
            invoice.accounting_payment_status = "skipped"
            invoice.save(update_fields=["accounting_payment_status", "updated_at"])
        return
    if invoice.accounting_sync_status != "synced" or not invoice.accounting_external_id:
        return  # factuur nog niet in het pakket: blijft pending tot de factuur-sync klaar is

    record_receipts(invoice, config.provider)
    rows = invoice.receipts.filter(provider=config.provider)
    for receipt_id in (
        rows.filter(booked_at__isnull=True).order_by("id").values_list("id", flat=True)
    ):
        receipt = _book_receipt_once(config, provider, invoice, receipt_id)
        if receipt is None:
            continue
        log_activity(
            tenant=invoice.tenant,
            actor=None,
            action="invoice_receipt_booked",
            target_type="Invoice",
            target_id=invoice.pk,
            target_label=invoice.invoice_number,
            changes={
                "pakket": config.provider,
                "soort": receipt.kind,
                "bedrag": f"{receipt.amount:.2f}",
                "boekstuknummer": receipt.entry_number,
            },
        )
    last = rows.filter(booked_at__isnull=False).order_by("-id").first()
    if last is None:
        if not invoice.is_paid and not invoice.is_credit_note:
            # Gestorneerd voordat de betaling was vastgelegd: niets ontvangen, niets te boeken.
            invoice.accounting_payment_status = "skipped"
            invoice.save(update_fields=["accounting_payment_status", "updated_at"])
        return  # betaald zonder kenmerk: blijft pending, net als bij Moneybird
    if invoice.accounting_payment_status != "synced" or (
        last.external_id != invoice.accounting_payment_external_id
    ):
        invoice.mark_payment_synced(last.external_id)
        AccountingSyncLog.objects.create(invoice=invoice, status="synced", provider=config.provider)


def _moneybird_mollie_ref(invoice: Invoice) -> str:
    """Het Mollie-kenmerk voor Moneybird; een al gestorneerde betaling telt niet meer.

    Zonder storno precies ``_get_mollie_transaction_id``. Na een storno zonder ander kenmerk:
    fout, de bakker registreert zelf (``moneybird_chargeback``).
    """
    from orders.services.moneybird_chargeback import charged_back_refs

    done = charged_back_refs(invoice)
    if not done:
        return _get_mollie_transaction_id(invoice)
    candidates = mollie_candidates(invoice, skip=done)
    if not candidates:
        raise AccountingSyncError(
            f"Factuur {invoice.invoice_number} staat op betaald, maar de enige "
            "gevonden betaling is gestorneerd. Registreer deze betaling zelf."
        )
    return candidates[0].ref


def _boek_kassa_ontvangsten_moneybird(config: Any, invoice: Invoice) -> bool:
    """Betaald aan de kassa: elke betaling apart op de kas (of pin) van de dagomzet.

    Eén Moneybird-betaling per kassabetaling, met het kenmerk ``kassa-<id>`` en het grootboek
    dat de dagomzet voor die betaalwijze gebruikt (``payment_target``). Elke geboekte rij
    bewaart haar id meteen, zodat een herkansing niets dubbel boekt. Geen kassabetaling:
    ``False``, de gewone route (Mollie, bitcoin) gaat door.
    """
    from orders.models import InvoiceReceipt
    from orders.services.daily_revenue_payment_sync import payment_target
    from orders.services.invoice_receipts import kassa_candidates, record_kassa_receipts
    from orders.services.providers.moneybird import push_payment

    kassa = kassa_candidates(invoice)
    if not kassa:
        return False
    record_kassa_receipts(invoice, config.provider, kassa)
    last = ""
    for receipt_id in invoice.receipts.filter(
        provider=config.provider, booked_at__isnull=True, kind=InvoiceReceipt.KIND_PAYMENT
    ).values_list("id", flat=True):
        with transaction.atomic():
            row = (
                InvoiceReceipt.objects.select_for_update(skip_locked=True)
                .filter(pk=receipt_id, tenant_id=invoice.tenant_id, booked_at__isnull=True)
                .first()
            )
            if row is None:
                continue
            _financial, ledger = payment_target(config, row.group)
            row.external_id = push_payment(
                config,
                external_invoice_id=invoice.accounting_external_id,
                transaction_identifier=row.source_ref,
                price=f"{row.amount:.2f}",
                payment_date=row.money_date.isoformat(),
                ledger_account_id=ledger,
            )
            row.booked_at = timezone.now()
            row.save(update_fields=["external_id", "booked_at"])
            last = row.external_id
    invoice.mark_payment_synced(last or invoice.accounting_payment_external_id or "kassa")
    AccountingSyncLog.objects.create(invoice=invoice, status="synced", provider=config.provider)
    return True


def sync_invoice_payment(invoice: Invoice) -> None:
    """Registreer de betaling van een factuur als betaald in de boekhouding.

    Fire-and-forget: vangt alle exceptions intern. Idempotent via de payment-status.
    Gating (alles moet kloppen, anders geen API-call):
    - actieve boekhoudkoppeling (`accounting_enabled` + `is_active`);
    - Moneybird, of een pakket op de afspraak dat betalingen boekt (Exact: per ontvangst,
      zie ``_sync_contract_receipts``);
    - factuur is betaald;
    - factuur is al naar Moneybird gesynct (`accounting_external_id` gevuld), anders
      blijft de status op `pending` tot de factuur-sync dat veld vult;
    - nog niet `synced` (anders idempotent skip).
    """
    if invoice.via_dagomzet:
        return  # kopiebon: de betaling staat al in de dagomzet
    _sync_invoice_payment(invoice)


def _sync_moneybird_payment(config: Any, invoice: Invoice) -> None:
    """De Moneybird-tak van ``sync_invoice_payment``; fouten gaan naar de aanroeper."""
    if invoice.is_credit_note:
        _push_credit_refund_payment(config, invoice)
        return
    from orders.services.moneybird_chargeback import reverse_payment

    if not invoice.is_paid:
        # Weer open na een storno: de geregistreerde betaling krijgt een tegenboeking.
        reverse_payment(config, invoice)
        return
    if not invoice.accounting_external_id:
        return  # factuur nog niet gesynct -> laat op pending, geen call
    if invoice.accounting_payment_status == "synced":
        return  # idempotent
    if _boek_kassa_ontvangsten_moneybird(config, invoice):
        return

    # Bitcoin eerst: dat is het specifieke geval (eigen kenmerk + tegenrekening).
    # Geen bitcoin-betaling -> het bestaande Mollie-pad, ongewijzigd.
    transaction_id = _get_bitcoin_transaction_id(invoice)
    financial_account_id = _get_bitcoin_financial_account_id(config) if transaction_id else ""
    mollie_ledger = ""
    if not transaction_id:
        transaction_id = _moneybird_mollie_ref(invoice)
        # Mollie-geld komt met de uitbetaling binnen, net als de Mollie-dagomzet:
        # op grootboek Tussenrekening Mollie (mapping 1300). Zonder rekening zette
        # Moneybird de betaling op "Te rubriceren ontvangen betalingen", waar hij
        # bleef staan (prod: 5 facturen, mei-sep 2026). Geen mapping = oude route.
        mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
        mollie_ledger = str(mapping.get("1300") or "")
    if not transaction_id:
        return  # fail-closed: geen kenmerk -> geen call, laat op pending

    from orders.services.providers.moneybird import ledger_for_financial_account, push_payment

    # Wallet is een kasboek-rekening: op het grootboek boeken, anders belandt de
    # betaling op "Te rubriceren ontvangen betalingen" (Lotus, 29-09-2026).
    try:
        ledger_account_id = ledger_for_financial_account(config, financial_account_id)
    except AccountingSyncError:
        # Grootboeken niet op te halen: oude route (rekening), niet de betaling blokkeren.
        logger.warning("accounting_bitcoin_ledger_lookup_failed")
        ledger_account_id = ""

    payment_date = (invoice.paid_at or timezone.now()).date().isoformat()
    external_id = push_payment(
        config,
        external_invoice_id=invoice.accounting_external_id,
        transaction_identifier=transaction_id,
        price=f"{invoice.total_incl_vat:.2f}",
        payment_date=payment_date,
        financial_account_id=financial_account_id,
        ledger_account_id=ledger_account_id or mollie_ledger,
    )
    invoice.mark_payment_synced(external_id)
    AccountingSyncLog.objects.create(invoice=invoice, status="synced", provider=config.provider)


def _sync_invoice_payment(invoice: Invoice) -> None:
    """De betaalsync zelf; zie ``sync_invoice_payment``."""
    config = None
    try:
        config = get_accounting_config(invoice.tenant)
        if not config:
            return
        from orders.services.providers.registry import uses_contract

        if uses_contract(config.provider):
            _sync_contract_receipts(config, invoice)
            return
        if config.provider != "moneybird":
            return  # geen pakket op de afspraak en geen Moneybird: laat status op skipped
        _sync_moneybird_payment(config, invoice)
    except AccountingSyncError as e:
        from orders.services.accounting_connection_notice import counts_as_attempt

        invoice.mark_payment_failed(count=counts_as_attempt(e))
        AccountingSyncLog.objects.create(
            invoice=invoice,
            status="failed",
            error_message=str(e),
            provider=getattr(config, "provider", "unknown"),
        )
        logger.warning(
            "accounting_payment_sync_failed",
            extra={"invoice": invoice.invoice_number, "error": str(e)},
        )
        # Directe in-app melding, symmetrisch met het factuurpad (niet pas na de nachtcron).
        _notify_payment_alert(invoice.tenant)
    except requests.RequestException as e:
        # Netwerkfout (timeout/connectie): markeer failed i.p.v. stil op pending.
        invoice.mark_payment_failed()
        AccountingSyncLog.objects.create(
            invoice=invoice,
            status="failed",
            error_message=str(e),
            provider=getattr(config, "provider", "unknown"),
        )
        logger.warning(
            "accounting_payment_sync_network_error",
            extra={"invoice": invoice.invoice_number, "error": str(e)},
        )
        _notify_payment_alert(invoice.tenant)
    except Exception:
        # Onverwachte fout (programmeerfout): nooit meer stil; markeer failed + meld.
        invoice.mark_payment_failed()
        AccountingSyncLog.objects.create(
            invoice=invoice,
            status="failed",
            error_message="Onverwachte fout",
            provider=getattr(config, "provider", "unknown"),
        )
        logger.exception("accounting_payment_sync_unexpected_error")
        _notify_payment_alert(invoice.tenant)
