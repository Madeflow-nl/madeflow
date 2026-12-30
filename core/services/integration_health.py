"""Read-only koppeling-status-service voor de operator-digest.

Bepaalt per LIVE-tenant per externe koppeling (Google Business, boekhouding,
pinterminal) of die ``gezond``, ``stuk``, ``verouderd`` of ``niet-gekoppeld`` is,
puur op basis van lokale DB-velden. Geen externe API-call, geen Alert-schrijven
(wij lezen alleen).

Een koppeling die op een *opgeslagen meting* leunt moet zijn eigen ouderdom
kennen. Anders blijft de laatst bekende waarde groen staan terwijl er allang
niets meer gemeten wordt, en is "gezond" niet te onderscheiden van "al een tijd
niets gehoord". Zie ``_is_stale``.

De boekhouding-stuk-bepaling gebruikt dezelfde canonieke bron als de bakker-Alert
(``Invoice.accounting_sync_status in FAILED_SYNC_STATUSES``, zie
``alerts/services.py``) zodat operator-blok en bakker-Alert nooit tegenspreken.

Lichte registry (``COUPLINGS``): een derde koppeling toevoegen is later 1 entry.
Alle queries zijn bounded (vast aantal, onafhankelijk van het aantal tenants).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from django.db.models import Count
from django.utils import timezone

from core.models import Tenant
from core.models.google_business import GoogleBusinessConfig
from core.services.tenant_filters import LIVE_FK, LIVE_Q
from orders.models import (
    FAILED_SYNC_STATUSES,
    AccountingConfig,
    AccountingDriftFinding,
    DailyRevenue,
    Invoice,
)
from orders.services.accounting_drift import DEFAULT_MAX_CALLS
from orders.services.accounting_drift import STATUS_UNCHECKED as DRIFT_STATUS_UNCHECKED
from payments.models import MollieTerminal

#: Onder deze ruimte gaat de bitcoin-rij in de digest op rood. Ruwweg EUR 250
#: bij een koers rond EUR 55.000 per BTC; genoeg voor een handvol bestellingen
#: voordat het kanaal vol zit.
BITCOIN_INBOUND_LOW_SATS = 450_000

#: Hoe oud een opgeslagen meting mag zijn voordat we hem niet meer als bewijs
#: tellen. De reconcile-cron draait elk half uur; vier keer dat interval geeft
#: ruimte voor een gemiste ronde zonder dat een stilstaande node een nacht lang
#: groen blijft.
MEASUREMENT_MAX_AGE = timedelta(hours=2)

Status = Literal["gezond", "stuk", "verouderd", "niet-gekoppeld", "niet-gemeten"]


@dataclass(frozen=True)
class CouplingStatus:
    """Status van 1 koppeling voor 1 tenant."""

    tenant_id: int
    tenant_name: str
    key: str
    label: str
    status: Status
    reason: str


@dataclass(frozen=True)
class Coupling:
    """Registry-entry: een koppeling met een builder die alle statussen levert."""

    key: str
    label: str
    builder: Callable[[str, str], list[CouplingStatus]]


def _is_stale(checked_at: datetime | None, max_age: timedelta = MEASUREMENT_MAX_AGE) -> bool:
    """Is een opgeslagen meting te oud om nog iets mee te beweren?

    Bedoeld voor koppelingen die een periodiek weggeschreven waarde lezen in
    plaats van live te meten. Zonder deze check blijft de laatste stand staan als
    de meting stilvalt, en claimt de digest ``gezond`` op basis van niets.

    ``None`` telt bewust niet als verouderd: nooit gemeten is een andere toestand
    (``niet-gekoppeld``) met een eigen melding, en die is al afgevangen door de
    beller.
    """
    if checked_at is None:
        return False
    return timezone.now() - checked_at > max_age


def _classify_active(is_active: bool, broken: bool, reason: str) -> tuple[Status, str]:
    """Vertaal (actief?, stuk?) naar een status + reden. Fail-closed op niet-actief."""
    if not is_active:
        return "niet-gekoppeld", ""
    if broken:
        return "stuk", reason
    return "gezond", ""


def _google_statuses(key: str, label: str) -> list[CouplingStatus]:
    """Google-koppeling: stuk = actief én ``last_error`` gevuld. 1 bounded query."""
    # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
    configs = GoogleBusinessConfig.objects.filter(LIVE_FK).values(
        "tenant_id", "tenant__name", "is_active", "last_error"
    )
    rows: list[CouplingStatus] = []
    for c in configs:
        error = c["last_error"] or ""
        status, reason = _classify_active(c["is_active"], bool(error), error)
        rows.append(
            CouplingStatus(
                tenant_id=c["tenant_id"],
                tenant_name=c["tenant__name"] or "",
                key=key,
                label=label,
                status=status,
                reason=reason,
            )
        )
    return rows


def _accounting_statuses(key: str, label: str) -> list[CouplingStatus]:
    """Boekhouding: stuk = actief én (``last_error`` gevuld óf gefaalde facturen
    óf gefaalde dagomzetten).

    3 bounded queries: alle accounting-configs + gefaalde-factuur-aantallen +
    gefaalde-dagomzet-aantallen per tenant, beide via dezelfde
    ``FAILED_SYNC_STATUSES`` als ``alerts/services.py`` zodat operator-blok en
    bakker-Alert nooit tegenspreken.
    """
    # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
    configs = AccountingConfig.objects.filter(LIVE_FK).values(
        "tenant_id", "tenant__name", "is_active", "last_error"
    )
    # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
    failed_invoices = Invoice.objects.filter(
        LIVE_FK, accounting_sync_status__in=FAILED_SYNC_STATUSES
    )
    failed_invoices_per_tenant = {
        e["tenant_id"]: e["count"]
        for e in failed_invoices.values("tenant_id").annotate(count=Count("id"))
    }
    # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
    failed_daily_revenues = DailyRevenue.objects.filter(
        LIVE_FK, accounting_sync_status__in=FAILED_SYNC_STATUSES
    )
    failed_daily_revenues_per_tenant = {
        e["tenant_id"]: e["count"]
        for e in failed_daily_revenues.values("tenant_id").annotate(count=Count("id"))
    }
    rows: list[CouplingStatus] = []
    for c in configs:
        error = c["last_error"] or ""
        failed_inv = failed_invoices_per_tenant.get(c["tenant_id"], 0)
        failed_dr = failed_daily_revenues_per_tenant.get(c["tenant_id"], 0)
        reason = error or _failed_records_reason(failed_inv, failed_dr)
        broken = bool(error or failed_inv or failed_dr)
        status, reason = _classify_active(c["is_active"], broken, reason)
        rows.append(
            CouplingStatus(
                tenant_id=c["tenant_id"],
                tenant_name=c["tenant__name"] or "",
                key=key,
                label=label,
                status=status,
                reason=reason,
            )
        )
    return rows


def _failed_invoice_phrase(failed: int) -> str:
    """Telwoord-frase voor gefaalde facturen ('N facturen'), of leeg bij 0."""
    if failed <= 0:
        return ""
    noun = "factuur" if failed == 1 else "facturen"
    return f"{failed} {noun}"


def _failed_daily_revenue_phrase(failed: int) -> str:
    """Telwoord-frase voor gefaalde dagomzetten ('N dagomzetten'), of leeg bij 0."""
    if failed <= 0:
        return ""
    noun = "dagomzet" if failed == 1 else "dagomzetten"
    return f"{failed} {noun}"


def _failed_records_reason(failed_invoices: int, failed_daily_revenues: int) -> str:
    """Gecombineerde stuk-reden met gedeelde staart 'niet geboekt'.

    Bv. "3 facturen + 2 dagomzetten niet geboekt", of los "2 dagomzetten niet
    geboekt" / "1 factuur niet geboekt". Leeg bij geen van beide. Operator-facing
    (digest); de bakker-Alert houdt zijn eigen, langere bewoording.
    """
    parts = [
        phrase
        for phrase in (
            _failed_invoice_phrase(failed_invoices),
            _failed_daily_revenue_phrase(failed_daily_revenues),
        )
        if phrase
    ]
    if not parts:
        return ""
    return " + ".join(parts) + " niet geboekt"


def _drift_backlog_reason(unchecked: int) -> str:
    """Reden-tekst als de sweep zijn achterstand niet meer kan inhalen, anders leeg.

    De nachtrun controleert hooguit ``DEFAULT_MAX_CALLS`` records; blijft er meer
    dan dat op een uitkomst wachten, dan is de achterstand structureel en wordt een
    deel van de boekingen nooit teruggelezen. Onder die grens is een restant normaal:
    de sweep rouleert en haalt het de volgende run in.
    """
    if unchecked <= DEFAULT_MAX_CALLS:
        return ""
    return f"{unchecked} boekingen wachten op controle; de nachtrun haalt dat niet in"


def _drift_statuses(key: str, label: str) -> list[CouplingStatus]:
    """Boekhouding-controle: stuk = open drift-alert of een structurele achterstand.

    2 bounded queries: de open ``accounting_drift_detected``-alerts per LIVE-tenant
    (de nachtrun ``check_accounting_drift`` is de enige schrijver) en het aantal
    findings dat nog op een uitkomst wacht. Alleen 'stuk'-rijen: de digest licht
    problemen uit, een gezond-rij per tenant-zonder-drift zou ruis zijn. Eén rij per
    tenant; drift en achterstand komen samen in de reden, zodat de digest niet twee
    regels voor dezelfde koppeling toont.
    """
    from alerts.models import Alert

    redenen: dict[int, tuple[str, list[str]]] = {}
    # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
    alerts = Alert.objects.filter(
        LIVE_FK, alert_type="accounting_drift_detected", is_read=False
    ).values("tenant_id", "tenant__name", "title")
    for a in alerts:
        naam, regels = redenen.setdefault(a["tenant_id"], (a["tenant__name"] or "", []))
        regels.append(a["title"] or "")

    backlog = (
        # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
        AccountingDriftFinding.objects.filter(LIVE_FK, status=DRIFT_STATUS_UNCHECKED)
        .values("tenant_id", "tenant__name")
        .annotate(aantal=Count("id"))
    )
    for row in backlog:
        reden = _drift_backlog_reason(row["aantal"])
        if not reden:
            continue
        naam, regels = redenen.setdefault(row["tenant_id"], (row["tenant__name"] or "", []))
        regels.append(reden)

    return [
        CouplingStatus(
            tenant_id=tenant_id,
            tenant_name=naam,
            key=key,
            label=label,
            status="stuk",
            reason=" + ".join(r for r in regels if r),
        )
        for tenant_id, (naam, regels) in redenen.items()
    ]


def _payout_statuses(key: str, label: str) -> list[CouplingStatus]:
    """Mollie-uitbetalingen: stuk = een open ``payout_mismatch``-alert.

    1 bounded query op de open alerts per LIVE-tenant (de nachtelijke
    payout-classificatie is de enige schrijver). De alert-titel draagt de
    escalatie-markering ("Patroon: ...") mee, zodat de operator-digest het patroon
    (2 op rij / >25 euro per jaar) zonder extra query uitlicht.
    """
    from alerts.models import Alert

    # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
    alerts = Alert.objects.filter(LIVE_FK, alert_type="payout_mismatch", is_read=False).values(
        "tenant_id", "tenant__name", "title"
    )
    return [
        CouplingStatus(
            tenant_id=a["tenant_id"],
            tenant_name=a["tenant__name"] or "",
            key=key,
            label=label,
            status="stuk",
            reason=a["title"] or "",
        )
        for a in alerts
    ]


def _pinterminal_statuses(key: str, label: str) -> list[CouplingStatus]:
    """Pinterminal: lokale koppeling gezond als minimaal 1 terminal actief is.

    2 bounded queries: alle LIVE-tenants + alle lokaal gekoppelde terminals voor
    LIVE-tenants. Geen Mollie-call; ``last_status`` komt uit de expliciete
    discovery/koppel-flow.

    ``last_status`` bestaat alleen voor Mollie. Een CCV-terminal wordt niet gemeten (CCV
    heeft geen aanroep om terminals op te vragen): zonder eigen CCV-sleutel is hij stuk,
    met sleutel "niet-gemeten", nooit groen zonder bewijs.
    """
    tenants = {t["id"]: t["name"] or "" for t in Tenant.objects.filter(LIVE_Q).values("id", "name")}
    terminals_by_tenant: dict[int, list[str]] = {tenant_id: [] for tenant_id in tenants}
    live_terminals = (
        # tenant-unscoped: operator-monitoring over alle LIVE-tenants (ADR-0008)
        MollieTerminal.objects.filter(LIVE_FK)
        .order_by()
        .values("tenant_id", "last_status", "provider", "tenant__payment_settings__ccv_api_key")
    )
    ccv_with_key: dict[int, bool] = {}
    for terminal in live_terminals:
        if terminal["provider"] == MollieTerminal.PROVIDER_CCV:
            ccv_with_key[terminal["tenant_id"]] = bool(
                terminal["tenant__payment_settings__ccv_api_key"]
            )
            continue
        terminals_by_tenant.setdefault(terminal["tenant_id"], []).append(
            str(terminal["last_status"] or "")
        )

    rows: list[CouplingStatus] = []
    for tenant_id, tenant_name in tenants.items():
        statuses = terminals_by_tenant.get(tenant_id, [])
        active_count = sum(1 for status in statuses if status == "active")
        if ccv_with_key.get(tenant_id) is False:
            status: Status = "stuk"
            reason = "CCV-terminal gekoppeld zonder CCV-sleutel"
        elif not statuses and tenant_id in ccv_with_key:
            status = "niet-gemeten"
            reason = "CCV-terminal: de status wordt niet gemeten"
        elif not statuses:
            status = "niet-gekoppeld"
            reason = ""
        elif active_count:
            status = "gezond"
            reason = (
                f"{active_count} actieve pinterminal"
                if active_count == 1
                else f"{active_count} actieve pinterminals"
            )
        else:
            status = "stuk"
            reason = "Geen actieve pinterminal"
        rows.append(
            CouplingStatus(
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                key=key,
                label=label,
                status=status,
                reason=reason,
            )
        )
    return rows


def _bitcoin_inbound_statuses(key: str, label: str) -> list[CouplingStatus]:
    """Bitcoin-ruimte: hoeveel er nog via Lightning ontvangen kan worden.

    Een Lightning-kanaal kan maar zoveel ontvangen. Zit het vol, dan valt de
    bitcoin-knop stil, en aan de toonbank staat er dan een klant bij. Deze rij
    zet dat in de dagelijkse digest, zodat de bakker het ziet aankomen.

    Leest UITSLUITEND de laatst gemeten stand uit de database
    (``btcpay_inbound_sats``, gevuld door de reconcile-cron). Geen node-call:
    dit draait in een mail-opbouw met een vast query-budget.

    Alleen tenants met bitcoin aan komen in de lijst. Nooit gemeten (geen
    node-sleutel) is bewust ``niet-gemeten`` en geen alarm: de meting is
    opt-in. Niet ``niet-gekoppeld``, want bitcoin zelf staat dan wel aan en
    betalen werkt (digest 15 okt 2026 las een bakkerij met OAuth-koppeling als "niet gekoppeld").

    Een meting die te lang niet ververst is telt niet meer als bewijs en wordt
    ``verouderd``: staat de node stil, dan blijft het laatst gemeten getal anders
    groen staan. Dat gebeurde in de nacht van 30 op 31 aug 2026, toen de node
    uren weg was en de digest van 00:05 een gezonde bitcoin-rij toonde.

    1 bounded query: alle LIVE-tenants met bitcoin plus hun payment-settings.
    """
    rows: list[CouplingStatus] = []
    tenants = (
        Tenant.objects.filter(LIVE_Q, bitcoin_enabled=True)
        .select_related("payment_settings")
        .order_by()
        .values(
            "id",
            "name",
            "payment_settings__btcpay_inbound_sats",
            "payment_settings__btcpay_inbound_checked_at",
            "payment_settings__btcpay_server_url",
            "payment_settings__btcpay_store_id",
            "payment_settings__btcpay_api_key",
            "payment_settings__btcpay_webhook_secret",
        )
    )
    for row in tenants:
        sats = row["payment_settings__btcpay_inbound_sats"]
        checked_at = row["payment_settings__btcpay_inbound_checked_at"]
        # Sinds de boekhoudwizard zet de eigenaar bitcoin zelf aan (besluit 7, 30 nov); zonder
        # wallet werkt betalen niet, dus dan nooit "betalen werkt" (keuze eigenaar 2 dec).
        linked = bool(
            row["payment_settings__btcpay_server_url"]
            and row["payment_settings__btcpay_store_id"]
            and row["payment_settings__btcpay_api_key"]
            and row["payment_settings__btcpay_webhook_secret"]
        )
        if not linked:
            status: Status = "niet-gekoppeld"
            reason = "bitcoin staat aan, maar de wallet (BTCPay) is niet gekoppeld"
        elif sats is None:
            status = "niet-gemeten"
            reason = "betalen werkt, node-sleutel voor de meting ontbreekt"
        elif _is_stale(checked_at):
            status = "verouderd"
            reason = "Laatste meting is te oud; node niet bereikt"
        elif sats <= 0:
            status = "stuk"
            reason = "Kanaal vol: bitcoin-betalingen komen niet meer binnen"
        elif sats < BITCOIN_INBOUND_LOW_SATS:
            status = "stuk"
            reason = f"Nog maar {sats:,} sats ruimte; maak ruimte vrij".replace(",", ".")
        else:
            status = "gezond"
            reason = f"{sats:,} sats ruimte".replace(",", ".")
        rows.append(
            CouplingStatus(
                tenant_id=row["id"],
                tenant_name=row["name"] or "",
                key=key,
                label=label,
                status=status,
                reason=reason,
            )
        )
    return rows


COUPLINGS: list[Coupling] = [
    Coupling(key="google_business", label="Google Business", builder=_google_statuses),
    Coupling(key="accounting", label="Boekhouding", builder=_accounting_statuses),
    Coupling(key="accounting_drift", label="Boekhouding-controle", builder=_drift_statuses),
    Coupling(key="payout", label="Uitbetalingen", builder=_payout_statuses),
    Coupling(key="pinterminal", label="Pinterminal", builder=_pinterminal_statuses),
    Coupling(key="bitcoin_inbound", label="Bitcoin-ruimte", builder=_bitcoin_inbound_statuses),
]


def build_integration_health() -> list[CouplingStatus]:
    """Bouw de koppeling-statussen voor alle LIVE-tenants in bounded queries."""
    rows: list[CouplingStatus] = []
    for coupling in COUPLINGS:
        rows.extend(coupling.builder(coupling.key, coupling.label))
    return rows
