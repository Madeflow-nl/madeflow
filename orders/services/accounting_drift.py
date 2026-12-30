"""Drift-controleur (Blok A): gesyncte boekingen teruglezen en vergelijken.

Leest read-only de eigen Moneybird-boekingen terug en vergelijkt ze met wat
MadeFlow lokaal heeft vastgelegd: bestaat de boeking nog en klopt het totaal.
Schrijft of corrigeert niets — repareren blijft mensenwerk. Zie
``docs/features/reconciliatie.md`` voor de lat en de teken-afleiding van het
vergelijk-totaal. Command, alert en cron komen in COMMIT_2.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Q
from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.models import AckScope, ReconciliationAck
from orders.models import AccountingDriftFinding, DailyRevenue, Invoice, RecordType
from orders.models.accounting import DailyRevenueDocumentType
from orders.services.accounting_credentials import get_secret
from orders.services.accounting_scope import only_this_package
from orders.services.contant_teruggave import is_verschuiving, verschoven_bedrag
from orders.services.providers import moneybird, moneybird_batch, moneybird_daily_revenue

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import AccountingConfig

# Uitkomst per record.
STATUS_OK = "ok"
STATUS_AMOUNT_MISMATCH = "amount_mismatch"
STATUS_MISSING = "missing"
STATUS_UNCHECKED = "unchecked"

# Venster: alleen gesyncte records van de laatste DRIFT_WINDOW_DAYS dagen.
DRIFT_WINDOW_DAYS = 60
# Plafond API-calls per run: voorkomt een call-storm; rest wordt expliciet als
# 'unchecked' gemeld (geen stille truncatie).
DEFAULT_MAX_CALLS = 100
# Tolerantie 0,00: MadeFlow schreef de boeking zelf, elke afwijking is betekenisvol.
AMOUNT_TOLERANCE = Decimal("0.00")
# Max aantal probleem-dagen dat de bakker-alert uitspelt; rest wordt geteld samengevat.
ALERT_DETAIL_LIMIT = 5


@dataclass(frozen=True)
class RecordDrift:
    """Drift-uitkomst voor één gecontroleerd record (dagomzet of factuur)."""

    record_id: int
    record_date: date
    status: str
    expected_total: Decimal | None = None
    booked_total: Decimal | None = None
    detail: str = ""
    # Bakker-leesbare identificatie ("dagomzet ..." / "factuur ..."); leeg -> datum-fallback.
    label: str = ""


@dataclass(frozen=True)
class DriftRunResult:
    """Samenvatting van één drift-run voor een tenant."""

    provider: str
    supported: bool = True
    skipped: bool = False
    skip_reason: str = ""
    records: list[RecordDrift] = field(default_factory=list)
    api_calls: int = 0
    unchecked_over_cap: int = 0
    # Deel van ``api_calls`` dat batch-aanvragen waren (``moneybird_batch``); de rest is los.
    batch_calls: int = 0

    def count(self, status: str) -> int:
        """Aantal records met de gegeven status."""
        return sum(1 for r in self.records if r.status == status)

    @property
    def checked(self) -> int:
        """Aantal records waarvoor een uitkomst is vastgesteld (niet unchecked)."""
        return sum(1 for r in self.records if r.status != STATUS_UNCHECKED)


def _has_credentials(config: AccountingConfig) -> bool:
    """True als er bruikbare Moneybird-credentials staan (token + administratie).

    Fail-closed-gate: zonder deze check zou de eerste teruglees-call met lege auth
    de deur uit gaan. Wordt vóór elke API-call getoetst zodat een ongekoppelde
    tenant nul calls doet.
    """
    creds = config.credentials or {}
    has_token = bool(get_secret(creds, "access_token") or get_secret(creds, "refresh_token"))
    has_admin = bool(creds.get("administration_id"))
    return has_token and has_admin


def _daily_revenue_candidates(config: AccountingConfig) -> Any:
    """Queryset gesyncte dagomzet-records binnen het drift-venster (tenant-gescoped)."""
    cutoff = timezone.localdate() - timedelta(days=DRIFT_WINDOW_DAYS)
    return only_this_package(
        DailyRevenue.objects.filter(
            tenant=config.tenant,
            accounting_sync_status="synced",
            date__gte=cutoff,
        ),
        config,
    )


def _invoice_candidates(config: AccountingConfig) -> Any:
    """Queryset gesyncte verkoopfacturen binnen het drift-venster (tenant-gescoped)."""
    cutoff = timezone.localdate() - timedelta(days=DRIFT_WINDOW_DAYS)
    return only_this_package(
        Invoice.objects.filter(
            tenant=config.tenant,
            accounting_sync_status="synced",
            is_credit_note=False,
            invoice_date__gte=cutoff,
        ).exclude(accounting_external_id=""),
        config,
    )


_NUMERIC_ID = r"^[0-9]+$"


def _estimated_calls(candidates: Any, batchable: Any) -> int:
    """Batch-records per portie van ``BATCH_SIZE``, de rest één call per record."""
    n_batch: int = batchable.count()
    n_total: int = candidates.count()
    return -(-n_batch // moneybird_batch.BATCH_SIZE) + n_total - n_batch


def estimate_drift_calls(config: AccountingConfig) -> tuple[int, int]:
    """Verwachte API-calls als ``(dagomzet, facturen)``, zonder één call te doen.

    Telt op dezelfde bron als de checks zelf. Numerieke id's van externe facturen en
    verkoopfacturen gaan in batches (``moneybird_batch``), memorialen en overige id's per
    record. De caller verdeelt hiermee het plafond (``split_call_budget``) op calls, niet op
    records: anders krijgen de memorialen te weinig (koude blik 1 okt 2026).
    """
    daily = _daily_revenue_candidates(config)
    daily_batch = daily.filter(
        accounting_document_type=DailyRevenueDocumentType.EXTERNAL_INVOICE,
        accounting_external_id__regex=_NUMERIC_ID,
    )
    invoices = _invoice_candidates(config)
    invoice_batch = invoices.filter(accounting_external_id__regex=_NUMERIC_ID)
    return _estimated_calls(daily, daily_batch), _estimated_calls(invoices, invoice_batch)


def split_call_budget(n_first: int, n_second: int, total: int) -> tuple[int, int]:
    """Verdeel ``total`` API-calls over twee soorten records: ``(eerste, tweede)``.

    Past alles binnen het plafond, dan krijgt ieder precies zijn eigen aantal. Zo
    niet, dan krijgt elke soort minstens de helft van het plafond en vloeit wat de
    ene niet nodig heeft terug naar de andere. Zonder deze verdeling eet de eerste
    soort het hele plafond op en wordt de tweede structureel nooit gecontroleerd
    (prod-bevinding 26-07-2026: alle facturen van een bakkerij bleven 'unchecked').
    """
    if n_first + n_second <= total:
        return n_first, n_second
    half = total // 2
    second = min(n_second, total - min(n_first, half))
    first = min(n_first, total - second)
    return first, second


def _sweep_sorted(records: list[Any], tenant: Tenant, record_type: str) -> list[Any]:
    """Sorteer de te controleren records op controle-urgentie.

    Volgorde: (1) records met een openstaand probleem (``amount_mismatch``/
    ``missing``), langst niet herbevestigd eerst, zodat een gevonden afwijking niet
    onder het plafond uit beeld raakt; (2) records zonder vastgestelde uitkomst
    (nooit gecheckt, of vorige run ``unchecked``), nieuwste eerst; (3) de rest
    oplopend op ``checked_at``, zodat de sweep rouleert en elk record binnen enkele
    runs langskomt. Eén bounded query op de opgeslagen findings.

    Let op: ``checked_at`` wordt bij élke run geschreven, ook voor een record dat
    juist niet gecontroleerd kón worden. Een ``unchecked``-finding telt daarom als
    "nog geen uitkomst" en niet als "net gecontroleerd"; anders zou een record dat
    onder het plafond viel achteraan aansluiten en de roulatie stilvallen.
    """
    findings = {
        finding.record_id: finding
        for finding in AccountingDriftFinding.objects.for_tenant(tenant).filter(
            record_type=record_type
        )
    }

    def sort_key(record: Any) -> tuple[int, float, int]:
        finding = findings.get(record.pk)
        record_date = getattr(record, "date", None) or record.invoice_date
        if finding is None or finding.status == STATUS_UNCHECKED:
            # Geen vastgestelde uitkomst: nieuwste eerst (negatieve ordinal = aflopend).
            return (1, float(-record_date.toordinal()), record.pk)
        if finding.status in (STATUS_AMOUNT_MISMATCH, STATUS_MISSING):
            return (0, finding.checked_at.timestamp(), record.pk)
        return (2, finding.checked_at.timestamp(), record.pk)

    return sorted(records, key=sort_key)


def _preflight(config: AccountingConfig) -> DriftRunResult | None:
    """Gedeelde gate: niet-ondersteunde provider of ontbrekende credentials.

    Returns een afgerond (skip)resultaat dat de caller direct teruggeeft, of
    ``None`` als de tenant gecontroleerd mag worden. Fail-closed: zonder
    credentials gaat er nul API-verkeer de deur uit.
    """
    if config.provider != "moneybird":
        return DriftRunResult(
            provider=config.provider,
            supported=False,
            skip_reason=f"Provider {config.provider!r} niet ondersteund voor drift-controle.",
        )
    if not _has_credentials(config):
        return DriftRunResult(
            provider=config.provider,
            skipped=True,
            skip_reason="Geen Moneybird-credentials; tenant overgeslagen.",
        )
    return None


def _dagomzet_label(record_date: date) -> str:
    return f"dagomzet {record_date.strftime('%d-%m-%Y')}"


def _classify(
    *,
    record_id: int,
    record_date: date,
    label: str,
    expected_total: Decimal,
    compare_to: Decimal,
    booked: Decimal | None,
    missing_detail: str,
) -> RecordDrift:
    """Uitkomst voor één record uit het teruggelezen bedrag (geen HTTP).

    ``compare_to`` is het bedrag waartegen ``booked`` vergeleken wordt (memoriaal: de
    absolute waarde, factuur: getekend); ``expected_total`` is wat in de finding komt.
    ``booked is None`` betekent: niet gevonden in Moneybird.
    """
    if booked is None:
        status, detail = STATUS_MISSING, missing_detail
    elif abs(booked - compare_to) > AMOUNT_TOLERANCE:
        status, detail = STATUS_AMOUNT_MISMATCH, f"Geboekt {booked}, verwacht {compare_to}."
    else:
        status, detail = STATUS_OK, ""
    return RecordDrift(
        record_id=record_id,
        record_date=record_date,
        status=status,
        expected_total=expected_total,
        booked_total=booked,
        detail=detail,
        label=label,
    )


def _unchecked(
    record_id: int, record_date: date, label: str, expected: Decimal, detail: str
) -> RecordDrift:
    return RecordDrift(
        record_id=record_id,
        record_date=record_date,
        status=STATUS_UNCHECKED,
        expected_total=expected,
        detail=detail,
        label=label,
    )


def _booked_from_document(doc: dict[str, Any]) -> Decimal:
    """Getekend ``total_price_incl_tax`` uit een batch-document; fail-closed op de vorm."""
    if "total_price_incl_tax" not in doc:
        raise AccountingSyncError("Moneybird batch-teruglees: onverwachte respons-vorm")
    return Decimal(str(doc["total_price_incl_tax"]))


def _prefetch(
    config: AccountingConfig, kind: str, external_ids: list[str], max_calls: int
) -> tuple[moneybird_batch.BatchResult, set[str]]:
    """Haal de numerieke id's in batches op, binnen ``max_calls``; zie Batch-teruglees.

    Returns ``(resultaat, id's die in de batch zaten)``. Id's buiten de batch (niet
    numeriek, of voorbij het plafond) leest de caller los terug of meldt hij als plafond.
    Een header-/tokenfout vóór de eerste aanvraag telt als één mislukte call voor alle id's.
    """
    numeric = list(dict.fromkeys(i for i in external_ids if i.isdigit()))
    batched = numeric[: max_calls * moneybird_batch.BATCH_SIZE]
    if not batched:
        return moneybird_batch.BatchResult(), set()
    try:
        return moneybird_batch.fetch_documents_by_ids(config, kind, batched), set(batched)
    except AccountingSyncError as exc:
        failed = dict.fromkeys(batched, str(exc))
        return moneybird_batch.BatchResult(failed=failed, calls=1), set(batched)


def _from_batch(batch: moneybird_batch.BatchResult, external_id: str) -> tuple[Decimal | None, str]:
    """``(geboekt, foutreden)`` voor een id dat in de batch zat; ``None`` = niet teruggekomen."""
    if external_id in batch.failed:
        return None, batch.failed[external_id]
    doc = batch.documents.get(external_id)
    if doc is None:
        return None, ""
    try:
        return _booked_from_document(doc), ""
    except AccountingSyncError as exc:
        return None, str(exc)


class _BatchFailed(AccountingSyncError):
    """De portie van dit record mislukte; de call telt al in ``BatchResult.calls``."""


def _check_one_daily_revenue(
    config: AccountingConfig,
    record: DailyRevenue,
    batch: moneybird_batch.BatchResult | None = None,
) -> tuple[RecordDrift, int]:
    """Lees één dagomzet-record terug en classificeer. Returns (uitkomst, n_api_calls).

    Met ``batch`` (externe factuur die in de batch zat) komt het bedrag uit de batch; niet
    teruggekomen = referentie-terugval, daarna pas ``missing``.
    """
    label = _dagomzet_label(record.date)
    external = record.accounting_document_type == DailyRevenueDocumentType.EXTERNAL_INVOICE
    # Externe factuur: het getekende factuurtotaal (ADR-0014); memoriaal: de debet-som is abs.
    compare_to = record.total_incl_vat if external else abs(record.total_incl_vat)
    if is_verschuiving(record):  # totaal nul, maar het memoriaal heeft een debet-som
        compare_to = verschoven_bedrag(record)
    try:
        booked, calls = _fetch_daily_revenue_booked(config, record, external, batch)
    except AccountingSyncError as exc:
        # Provider faalde (timeout/500/onverwachte vorm): niet gecheckt, geen crash. Reken
        # minstens 1 call zodat het plafond ook bij fouten oploopt, behalve bij een mislukte
        # batch-portie: die call is al geteld.
        detail = f"Teruglezen mislukt: {exc}"
        calls = 0 if isinstance(exc, _BatchFailed) else 1
        return _unchecked(record.pk, record.date, label, record.total_incl_vat, detail), calls
    drift = _classify(
        record_id=record.pk,
        record_date=record.date,
        label=label,
        expected_total=record.total_incl_vat,
        compare_to=compare_to,
        booked=booked,
        missing_detail="Boeking niet gevonden in Moneybird (verwijderd?).",
    )
    return drift, calls


def _fetch_daily_revenue_booked(
    config: AccountingConfig,
    record: DailyRevenue,
    external: bool,
    batch: moneybird_batch.BatchResult | None,
) -> tuple[Decimal | None, int]:
    """Geboekt bedrag + losse calls; raised ``AccountingSyncError`` bij een providerfout."""
    if not external:
        return moneybird.fetch_daily_revenue_booked_total(
            config, record.to_export_dict(), external_id=record.accounting_external_id
        )
    external_id = record.accounting_external_id
    if batch is not None:
        booked, reden = _from_batch(batch, external_id)
        if reden:
            raise _BatchFailed(reden)
        if booked is not None:
            return booked, 0
        external_id = ""  # niet teruggekomen: meteen de referentie-terugval
    return moneybird_daily_revenue.fetch_external_invoice_booked_total(
        config, record.to_export_dict(), external_id=external_id
    )


def _sweep(
    records: list[Any],
    batched: set[str],
    max_calls: int,
    spent: int,
    check: Callable[[Any, bool], tuple[RecordDrift, int]],
    over_cap_drift: Callable[[Any], RecordDrift],
    needs_fallback: Callable[[Any], bool],
) -> tuple[list[RecordDrift], int, int]:
    """Gedeelde lus: batch-records zonder call, de rest los tot het plafond.

    ``needs_fallback``: een batch-record dat toch een losse call nodig heeft (externe factuur
    die niet terugkwam); ook die stopt bij het plafond (koude blik 1 okt 2026).
    Returns ``(uitkomsten, totaal calls, aantal boven het plafond)``.
    """
    results: list[RecordDrift] = []
    api_calls, over_cap = spent, 0
    for record in records:
        in_batch = record.accounting_external_id in batched
        needs_call = not in_batch or needs_fallback(record)
        if needs_call and api_calls >= max_calls:
            over_cap += 1
            results.append(over_cap_drift(record))
            continue
        drift, calls = check(record, in_batch)
        api_calls += calls
        results.append(drift)
    return results, api_calls, over_cap


_OVER_CAP_DETAIL = "Plafond API-calls bereikt; niet gecheckt deze run."


def check_daily_revenue_drift(
    config: AccountingConfig, *, max_calls: int = DEFAULT_MAX_CALLS
) -> DriftRunResult:
    """Vergelijk de gesyncte dagomzet-boekingen van een tenant met Moneybird.

    Leest per gesynct ``DailyRevenue``-record (laatste ``DRIFT_WINDOW_DAYS`` dagen)
    de Moneybird-boeking terug en classificeert ok / amount_mismatch / missing /
    unchecked. Externe facturen met een numeriek id gaan eerst in batches
    (``moneybird_batch``), memorialen en de rest per record. Read-only; schrijft niets.
    Fail-closed bij een niet-ondersteunde provider en bij ontbrekende credentials
    (tenant geskipt, nul API-calls). Bij het bereiken van ``max_calls`` wordt de rest
    expliciet als unchecked gemeld (geen stille truncatie). De volgorde komt van
    ``_sweep_sorted``: openstaande problemen eerst, dan nooit gecheckt, dan langst
    geleden gecontroleerd. Alle queries zijn tenant-gescoped.
    """
    early = _preflight(config)
    if early is not None:
        return early

    records = _sweep_sorted(
        list(_daily_revenue_candidates(config)), config.tenant, RecordType.DAILY_REVENUE
    )
    external_ids = [
        r.accounting_external_id
        for r in records
        if r.accounting_document_type == DailyRevenueDocumentType.EXTERNAL_INVOICE
    ]
    batch, batched = _prefetch(config, "external_sales_invoices", external_ids, max_calls)

    def check(record: DailyRevenue, in_batch: bool) -> tuple[RecordDrift, int]:
        return _check_one_daily_revenue(config, record, batch if in_batch else None)

    def over_cap(record: DailyRevenue) -> RecordDrift:
        label = _dagomzet_label(record.date)
        return _unchecked(record.pk, record.date, label, record.total_incl_vat, _OVER_CAP_DETAIL)

    def needs_fallback(record: DailyRevenue) -> bool:
        ext_id = record.accounting_external_id
        return ext_id not in batch.documents and ext_id not in batch.failed

    results, api_calls, n_over = _sweep(
        records, batched, max_calls, batch.calls, check, over_cap, needs_fallback
    )
    return DriftRunResult(
        provider=config.provider,
        records=results,
        api_calls=api_calls,
        unchecked_over_cap=n_over,
        batch_calls=batch.calls,
    )


def _invoice_label(invoice_number: str) -> str:
    return f"factuur {invoice_number}"


def _check_one_invoice(
    config: AccountingConfig,
    invoice: Invoice,
    batch: moneybird_batch.BatchResult | None = None,
) -> tuple[RecordDrift, int]:
    """Lees één gesyncte factuur terug en classificeer. Returns (uitkomst, n_api_calls).

    Met ``batch``: bedrag uit de batch, niet teruggekomen = direct ``missing`` (zoals een
    404 bij de losse GET); zonder: de losse GET.
    """
    label = _invoice_label(invoice.invoice_number)
    expected = invoice.total_incl_vat
    try:
        if batch is not None:
            booked, reden = _from_batch(batch, invoice.accounting_external_id)
            if reden:
                raise _BatchFailed(reden)
            calls = 0
        else:
            booked, calls = moneybird.fetch_invoice_booked_total(
                config, external_id=invoice.accounting_external_id
            )
    except AccountingSyncError as exc:
        detail = f"Teruglezen mislukt: {exc}"
        calls = 0 if isinstance(exc, _BatchFailed) else 1
        return _unchecked(invoice.pk, invoice.invoice_date, label, expected, detail), calls
    drift = _classify(
        record_id=invoice.pk,
        record_date=invoice.invoice_date,
        label=label,
        expected_total=expected,
        compare_to=expected,
        booked=booked,
        missing_detail="Factuur niet gevonden in Moneybird (verwijderd?).",
    )
    return drift, calls


def check_invoice_drift(
    config: AccountingConfig, *, max_calls: int = DEFAULT_MAX_CALLS
) -> DriftRunResult:
    """Vergelijk de gesyncte verkoopfacturen van een tenant met Moneybird.

    Zelfde techniek en resultaat-vormen als ``check_daily_revenue_drift``, maar voor
    gesyncte niet-credit facturen (met ``accounting_external_id``) van de laatste
    ``DRIFT_WINDOW_DAYS`` dagen; numerieke id's in batches, de rest per record. Facturen
    zonder extern id worden overgeslagen (nooit gesynct -> nooit 'missing'). Read-only;
    tenant-gescoped. ``max_calls`` is het voor dit deel gereserveerde run-plafond (het
    command verdeelt het met ``split_call_budget`` over dagomzet en facturen).
    """
    early = _preflight(config)
    if early is not None:
        return early

    invoices = _sweep_sorted(list(_invoice_candidates(config)), config.tenant, RecordType.INVOICE)
    ids = [inv.accounting_external_id for inv in invoices]
    batch, batched = _prefetch(config, "sales_invoices", ids, max_calls)

    def check(invoice: Invoice, in_batch: bool) -> tuple[RecordDrift, int]:
        return _check_one_invoice(config, invoice, batch if in_batch else None)

    def over_cap(invoice: Invoice) -> RecordDrift:
        label = _invoice_label(invoice.invoice_number)
        expected = invoice.total_incl_vat
        return _unchecked(invoice.pk, invoice.invoice_date, label, expected, _OVER_CAP_DETAIL)

    # Een verkoopfactuur die niet terugkwam is direct 'missing': nooit een losse call.
    results, api_calls, n_over = _sweep(
        invoices, batched, max_calls, batch.calls, check, over_cap, lambda _inv: False
    )
    return DriftRunResult(
        provider=config.provider,
        records=results,
        api_calls=api_calls,
        unchecked_over_cap=n_over,
        batch_calls=batch.calls,
    )


def _euro(amount: Decimal) -> str:
    """Formatteer een bedrag als bakker-leesbaar euro-bedrag (komma-decimaal)."""
    return f"{amount:.2f}".replace(".", ",")


def summarize_drift_for_alert(*results: DriftRunResult) -> tuple[int, str]:
    """Vat één of meer drift-runs samen voor de bakker-alert: ``(aantal, bericht)``.

    Combineert dagomzet- en factuur-drift in één bericht. Problemen = records met
    ``amount_mismatch`` of ``missing`` (``unchecked`` telt niet als probleem: dat is
    een controle die niet lukte, geen vastgestelde fout). Per probleem de
    bakker-leesbare identificatie (``record.label``, bv. "dagomzet 01-05-2026" of
    "factuur MF-2026-0001"; valt terug op de datum) plus de details (afwijkend bedrag
    met beide bedragen, of "niet meer gevonden"). Afgekapt op ``ALERT_DETAIL_LIMIT``
    regels. Geen problemen -> ``(0, "")`` zodat de caller de alert kan sluiten.
    """
    problems = [
        record
        for result in results
        for record in result.records
        if record.status in (STATUS_AMOUNT_MISMATCH, STATUS_MISSING)
    ]
    return _summarize_problems(problems)


def _summarize_problems(problems: list[Any]) -> tuple[int, str]:
    """Formatteer een lijst probleem-records tot ``(aantal, bericht)``.

    Werkt op zowel in-memory ``RecordDrift`` als opgeslagen ``AccountingDriftFinding``
    (beide hebben status/label/record_date/expected_total/booked_total). Afgekapt op
    ``ALERT_DETAIL_LIMIT`` regels; geen problemen -> ``(0, "")``.
    """
    if not problems:
        return 0, ""

    lines: list[str] = []
    for record in problems[:ALERT_DETAIL_LIMIT]:
        ident = record.label or record.record_date.strftime("%d-%m-%Y")
        if getattr(record, "record_type", None) in MONTH_CHECK_RECORD_TYPES:
            lines.append(f"{ident}: {record.detail}")  # booked_total is daar de afwijking
        elif record.status == STATUS_AMOUNT_MISMATCH and record.booked_total is not None:
            expected = abs(record.expected_total) if record.expected_total is not None else None
            expected_str = _euro(expected) if expected is not None else "?"
            lines.append(
                f"{ident}: geboekt EUR {_euro(record.booked_total)}, verwacht EUR {expected_str}"
            )
        elif record.status == STATUS_UNCHECKED:
            lines.append(f"{ident}: kon niet gecontroleerd worden ({record.detail})")
        elif getattr(record, "record_type", None) in EINDTOETS_RECORD_TYPES:
            lines.append(f"{ident}: {record.detail}")
        else:
            lines.append(f"{ident}: niet meer gevonden in de boekhouding")
    remaining = len(problems) - ALERT_DETAIL_LIMIT
    if remaining > 0:
        lines.append(f"... en nog {remaining}")
    return len(problems), "\n".join(lines)


# Welke ack-scope hoort bij welk drift-record-type. Gedeelde bron voor zowel de
# ack-bewuste telling (hier) als de verklaar-actie (orders/services/drift_ack.py).
# De eindtoets (ADR-0014): "niet gecontroleerd" telt hier wél als probleem. Een btw-controle
# die structureel niet kan draaien mag nooit als "alles sluit aan" op het scherm staan
# (koude blik 27 sep). Voor de dagomzet- en factuur-drift blijft unchecked stil, zoals was.
# Exact sinds 26 nov 2026: ook daar mag "niet uitgevoerd" nooit als "alles sluit aan" staan.
EINDTOETS_RECORD_TYPES: tuple[str, ...] = (
    RecordType.VAT_REPORT,
    RecordType.UNCATEGORIZED,
    RecordType.EXACT_MONTH,
    RecordType.SNELSTART_MONTH,
)

# Eindtoets per maand van een pakket op de afspraak: booked_total is de afwijking in totaal.
MONTH_CHECK_RECORD_TYPES: tuple[str, ...] = (RecordType.EXACT_MONTH, RecordType.SNELSTART_MONTH)

ACK_SCOPE_BY_RECORD_TYPE: dict[str, str] = {
    RecordType.DAILY_REVENUE: AckScope.DRIFT_DAILY_REVENUE,
    RecordType.INVOICE: AckScope.DRIFT_INVOICE,
    RecordType.VAT_REPORT: AckScope.DRIFT_VAT_REPORT,
    RecordType.UNCATEGORIZED: AckScope.DRIFT_UNCATEGORIZED,
    RecordType.EXACT_MONTH: AckScope.DRIFT_EXACT_MONTH,
    RecordType.SNELSTART_MONTH: AckScope.DRIFT_SNELSTART_MONTH,
}


# Elke bevinding hoort bij één pakket: alleen de run van dat pakket herkeurt hem. Na een wissel
# naar een ander pakket telt hij niet meer mee (koude blik 6g en 6h: anders blijft hij voorgoed
# in de bel). Dagomzet, factuur, btw-rapport en ongecategoriseerd zijn de Moneybird-controle.
_OWNED_BY: dict[str, str] = {
    RecordType.EXACT_MONTH: "exact",
    RecordType.SNELSTART_MONTH: "snelstart",
    RecordType.DAILY_REVENUE: "moneybird",
    RecordType.INVOICE: "moneybird",
    RecordType.VAT_REPORT: "moneybird",
    RecordType.UNCATEGORIZED: "moneybird",
}


def _current_findings(tenant: Tenant) -> Any:
    """De opgeslagen bevindingen zonder die van een pakket dat niet (meer) gekoppeld is.

    Kijkt naar de actieve koppeling zelf, los van de schakelaar ``accounting_enabled``: die zegt
    of MadeFlow boekt, niet bij welk pakket een bevinding hoort.
    """
    from orders.models import AccountingConfig

    config = AccountingConfig.objects.filter(tenant=tenant, is_active=True).first()
    current = config.provider if config is not None else ""
    foreign = [kind for kind, owner in _OWNED_BY.items() if owner != current]
    return AccountingDriftFinding.objects.for_tenant(tenant).exclude(record_type__in=foreign)


def persist_drift_findings(
    tenant: Tenant,
    *,
    daily_revenue: DriftRunResult,
    invoice: DriftRunResult,
) -> None:
    """Sla de laatste drift-uitkomst per record op (upsert in ``AccountingDriftFinding``).

    Read-only richting Moneybird blijft; dit voegt alleen lokale opslag toe zodat het
    scherm en de verklaar-knop een anker hebben. Upsert per (tenant, record_type,
    record_id): de bestaande rij wordt overschreven, ook met ``unchecked`` (= eerlijke
    laatste uitkomst). ``checked_at`` is de run-tijd.
    """
    checked_at = timezone.now()
    for record_type, result in (
        (RecordType.DAILY_REVENUE, daily_revenue),
        (RecordType.INVOICE, invoice),
    ):
        for record in result.records:
            AccountingDriftFinding.objects.update_or_create(
                tenant=tenant,
                record_type=record_type,
                record_id=record.record_id,
                defaults={
                    "record_date": record.record_date,
                    "label": record.label,
                    "status": record.status,
                    "expected_total": record.expected_total,
                    "booked_total": record.booked_total,
                    "detail": record.detail,
                    "checked_at": checked_at,
                },
            )


def summarize_drift_from_findings(tenant: Tenant) -> tuple[int, str]:
    """Ack-bewuste probleem-telling + bericht uit de opgeslagen findings.

    Een ``amount_mismatch`` wordt gedempt zodra de bakker hem verklaarde met een
    ``ReconciliationAck`` waarvan ``accepted_value`` gelijk is aan de huidige
    ``ack_value_for`` (zelfde scope + record). ``missing`` wordt nooit gedempt: een
    verdwenen boeking blijft melden. Twee queries (findings + acks), geen N+1; de bron
    is dezelfde opslag als het scherm, zodat melding en scherm niet uiteenlopen.
    """
    findings = list(
        _current_findings(tenant).filter(
            Q(status__in=(STATUS_AMOUNT_MISMATCH, STATUS_MISSING))
            | Q(record_type__in=EINDTOETS_RECORD_TYPES, status=STATUS_UNCHECKED)
        )
    )
    acks = {
        (ack.scope, ack.key): ack.accepted_value
        for ack in ReconciliationAck.objects.for_tenant(tenant).filter(
            scope__in=tuple(ACK_SCOPE_BY_RECORD_TYPE.values())
        )
    }
    problems = [finding for finding in findings if not _finding_is_acked(finding, acks)]
    return _summarize_problems(problems)


@dataclass(frozen=True)
class DriftAlertSummary:
    """Ack-bewuste telling voor de melding, gesplitst naar soort probleem.

    ``deviating`` = afwijkend of verdwenen; ``unchecked`` = een eindtoets die niet kon
    draaien (bijv. een Moneybird-429). Gescheiden zodat de melding een gemiste controle
    niet als afwijking in de boeken brengt (prod-bevinding 1 okt 2026).
    """

    deviating: int
    unchecked: int
    message: str


def summarize_drift_counts_from_findings(tenant: Tenant) -> DriftAlertSummary:
    """Als ``summarize_drift_from_findings``, met de telling gesplitst naar soort.

    Zelfde bron en zelfde ack-weging; de som van beide tellers is gelijk aan het aantal
    uit ``summarize_drift_from_findings``.
    """
    total, message = summarize_drift_from_findings(tenant)
    unchecked = (
        _current_findings(tenant)
        .filter(record_type__in=EINDTOETS_RECORD_TYPES, status=STATUS_UNCHECKED)
        .count()
    )
    return DriftAlertSummary(deviating=total - unchecked, unchecked=unchecked, message=message)


def ack_value_for(finding: AccountingDriftFinding) -> Decimal | None:
    """Het bedrag dat een verklaring vastlegt en waarmee de demping later vergelijkt.

    Dagomzet en factuur: het geboekte bedrag (één vast document). Eindtoets: het verschil
    geboekt min verwacht, want het maandtotaal groeit elke nacht terwijl een losse
    Moneybird-creditnota hetzelfde verschil blijft geven (prod okt 2026: -2,15).
    ``None`` als een benodigd bedrag ontbreekt (dan valt er niets te verklaren).
    """
    if finding.booked_total is None:
        return None
    if finding.record_type in EINDTOETS_RECORD_TYPES:
        if finding.expected_total is None:
            return None
        return finding.booked_total - finding.expected_total
    return finding.booked_total


def finding_is_acked(finding: AccountingDriftFinding) -> bool:
    """True als deze ene finding nu door een verklaring gedempt is (één query).

    Voor callers buiten de telling, zoals de eindtoets die bij een mislukte controle moet
    weten of de oude afwijking verklaard was.
    """
    scope = ACK_SCOPE_BY_RECORD_TYPE.get(finding.record_type)
    if scope is None:
        return False
    acks = {
        (ack.scope, ack.key): ack.accepted_value
        for ack in ReconciliationAck.objects.for_tenant(finding.tenant).filter(
            scope=scope, key=str(finding.record_id)
        )
    }
    return _finding_is_acked(finding, acks)


def _finding_is_acked(
    finding: AccountingDriftFinding, acks: dict[tuple[str, str], Decimal]
) -> bool:
    """True als deze finding door een geldige ack gedempt is.

    Alleen ``amount_mismatch`` met een ack op hetzelfde record én een ``accepted_value``
    gelijk aan de huidige ``ack_value_for``. ``missing`` nooit (blijft melden).
    """
    if finding.status != STATUS_AMOUNT_MISMATCH:
        return False
    scope = ACK_SCOPE_BY_RECORD_TYPE.get(finding.record_type)
    if scope is None:
        return False
    accepted = acks.get((scope, str(finding.record_id)))
    current = ack_value_for(finding)
    return accepted is not None and current is not None and accepted == current


def drift_findings_for_screen(
    tenant: Tenant,
) -> tuple[list[AccountingDriftFinding], list[AccountingDriftFinding], datetime | None]:
    """Lijsten voor het Boekhouding-controle-scherm: ``(open, verklaard, last_checked)``.

    - ``open`` = ongedempte ``amount_mismatch`` + alle ``missing`` (vragen aandacht).
    - ``verklaard`` = ``amount_mismatch`` die door een ack met gelijke ``ack_value_for``
      gedempt is (ingeklapte "Eerder verklaard"-sectie, terugdraaibaar).
    - ``last_checked`` = run-tijd van de meest recente controle (voor de groene state).

    Read-side, geen Moneybird-call. Twee queries (findings + acks); de findings zijn
    begrensd door het drift-venster, dus we laden ze in één keer en splitsen in Python.
    """
    findings = list(_current_findings(tenant).order_by("-record_date"))
    acks = {
        (ack.scope, ack.key): ack.accepted_value
        for ack in ReconciliationAck.objects.for_tenant(tenant).filter(
            scope__in=tuple(ACK_SCOPE_BY_RECORD_TYPE.values())
        )
    }
    open_problems: list[AccountingDriftFinding] = []
    verklaard: list[AccountingDriftFinding] = []
    last_checked: datetime | None = None
    for finding in findings:
        if last_checked is None or finding.checked_at > last_checked:
            last_checked = finding.checked_at
        if finding.status not in (STATUS_AMOUNT_MISMATCH, STATUS_MISSING) and not (
            finding.record_type in EINDTOETS_RECORD_TYPES and finding.status == STATUS_UNCHECKED
        ):
            continue
        if _finding_is_acked(finding, acks):
            verklaard.append(finding)
        else:
            open_problems.append(finding)
    return open_problems, verklaard, last_checked
