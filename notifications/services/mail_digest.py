"""Aggregatie voor de dagelijkse mail-digest aan platform-eigenaar (Laag 3).

`build_mail_digest(window_hours=24)` bouwt de volledige template-context in
EXACT 2 queries op `EmailDeliveryLog`:

1. Een aggregatie-query (`values().annotate(Count())`) voor bezorgd / spam /
   temporary-fail tellingen per tenant.
2. Een tweede query die alleen de gefaalde (permanent_fail) logs in het venster
   ophaalt, om in Python via `classify_bounce` te splitsen in
   ADRES_ONGELDIG / VERZENDER_GEBLOKKEERD / ONBEKEND. Bounded omdat alleen de
   echte failures opgehaald worden.

Demo + trial-tenants worden uitgesloten via `LIVE_FK` uit platform_admin.
Probleem-tenants (bounces met eigenaar MadeFlow) komen bovenaan uitgelicht.

Daarnaast voegt `build_mail_digest` het koppeling-statusblok (via
`core.services.integration_health.build_integration_health`), de
voltooi-herinnering en de hartslag (`heartbeat.build_heartbeat`) toe. Koppeling =
6 bounded queries (Google-configs, accounting-configs, gefaalde-factuur-aggregatie,
gefaalde-dagomzet-aggregatie, open drift-alerts, open payout-mismatch-alerts); de
voltooi-herinnering 1 LIVE_FK-aggregatie; de hartslag 1 aggregatie over alle live
tenants (blocked_dates-check alleen bij alarm). De dode-man-check draait op externe
API's (geen DB-query). Plus 1 aggregatie op `FailedOutboundEmail` voor de open
pre-send dead-letters (COMMIT_6), 1 query voor de sender-block-bounce-teller over
7 dagen (COMMIT_9) en 1 query voor het sterren-blok (`rating_digest`). Het totale query-budget is vast en wordt bewaakt door
`test_mail_digest.py::assertNumQueries`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import Count
from django.utils import timezone

from core.services.integration_health import CouplingStatus, build_integration_health
from core.services.monitoring.deadman import (
    STATE_NOT_CONFIGURED,
    DeadmanCheck,
)
from core.services.monitoring.disk_usage import DiskUsage, build_disk_usage
from core.services.monitoring.lynis import LynisStatus, lynis_voor_digest
from core.services.monitoring.posthog import check_posthog_alive
from core.services.monitoring.sentry import check_sentry_alive
from core.services.tenant_filters import LIVE_FK
from notifications.bounce_classification import (
    BounceCategory,
    BounceClassification,
    BounceOwner,
    classify_bounce,
)
from notifications.models import EmailDeliveryLog, FailedOutboundEmail
from notifications.services.heartbeat import (
    STATE_DEVIATION,
    STATE_NO_BASELINE,
    STATE_NORMAL,
    TenantHeartbeatRow,
    build_heartbeat,
)
from notifications.services.rating_digest import RatingDigest, build_rating_digest

if TYPE_CHECKING:
    pass


@dataclass
class TenantCouplings:
    """Koppeling-statussen van 1 bakker, gegroepeerd voor de digest-template."""

    tenant_name: str
    statuses: list[CouplingStatus] = field(default_factory=list)


@dataclass
class PickupOverdueRow:
    """Aantal wachtende contante bestellingen voor 1 bakker (voltooi-herinnering)."""

    tenant_name: str
    count: int


@dataclass
class TenantDigestRow:
    """Een regel in de digest: tellingen + classificatie-splitsing voor 1 tenant."""

    tenant_id: int
    tenant_name: str
    delivered: int = 0
    temporary: int = 0
    spam: int = 0
    adres_ongeldig: int = 0
    verzender_geblokkeerd: int = 0
    onbekend: int = 0
    # Pre-send dead-letters (mails die nooit uitgingen, COMMIT_6). Apart van de
    # post-send bounce-tellingen hierboven; telt de open backlog, niet ge-windowed.
    dead_letter: int = 0

    @property
    def totaal_verstuurd(self) -> int:
        return (
            self.delivered
            + self.temporary
            + self.spam
            + self.adres_ongeldig
            + self.verzender_geblokkeerd
            + self.onbekend
        )

    @property
    def totaal_problemen(self) -> int:
        return self.adres_ongeldig + self.verzender_geblokkeerd + self.spam + self.onbekend

    @property
    def has_madeflow_problem(self) -> bool:
        """True als deze tenant problemen heeft die MadeFlow moet oplossen."""
        return self.verzender_geblokkeerd > 0 or self.onbekend > 0


@dataclass
class MailDigestData:
    """Volledige template-context voor de digest-mail."""

    window_hours: int
    window_start: object  # datetime; `object` omdat dataclass + mypy + tz lastig
    tenants: list[TenantDigestRow] = field(default_factory=list)
    problem_tenants: list[TenantDigestRow] = field(default_factory=list)
    couplings: list[CouplingStatus] = field(default_factory=list)
    pickup_overdue: list[PickupOverdueRow] = field(default_factory=list)
    heartbeat: list[TenantHeartbeatRow] = field(default_factory=list)
    deadman: list[DeadmanCheck] = field(default_factory=list)
    # Schijfruimte van server + offsite backupserver. Bewust een vaste regel in
    # elke digest i.p.v. een drempel-alert: een alarm dat alleen boven de grens
    # mailt, is niet te onderscheiden van een alarm dat stuk is (zie disk_usage).
    disk: list[DiskUsage] = field(default_factory=list)
    # Nachtelijke Lynis-run op de host: hardening-index en alleen NIEUWE waarschuwingen
    # vragen aandacht. None = bewaking uit op deze server (LYNIS_MONITOR_ENABLED).
    lynis: LynisStatus | None = None
    # Sender-block-bounces (RBL) over de laatste 7 dagen, totaal over alle live
    # tenants. De drempel voor een eventuele Mailgun-escalatie; los van het
    # digest-venster (window_hours) zodat een patroon over de week zichtbaar is.
    sender_block_7d: int = 0
    # Sterren van de eigen bakkerij (zie rating_digest). None = geen slug ingesteld.
    ratings: RatingDigest | None = None
    # Controlegetal van het logboek van de AI-assistenten (ADR-0019): het anker van vandaag
    # per betrokken tenant verlaat zo elke nacht de server. 2 queries.
    agent_ankers: list[Any] = field(default_factory=list)

    @property
    def deadman_alerts(self) -> list[DeadmanCheck]:
        """Bewakingsbronnen die aandacht vragen (stil of gefaald)."""
        return [c for c in self.deadman if c.is_alert]

    @property
    def disk_alerts(self) -> list[DiskUsage]:
        """Opslagplekken die aandacht vragen (krap, kritiek of onmeetbaar)."""
        return [d for d in self.disk if d.is_alert]

    @property
    def deadman_unconfigured(self) -> list[DeadmanCheck]:
        """Bronnen zonder key ('uit'): niet te controleren - geen alarm, maar ook
        niet 'gezond'. De banner mag bij een blinde bron geen groen claimen
        (fail-open vermijden); 'uit' blijft wel niet-pagend."""
        return [c for c in self.deadman if c.state == STATE_NOT_CONFIGURED]

    @property
    def heartbeat_deviations(self) -> list[TenantHeartbeatRow]:
        """AFWIJKING-rijen (bovenaan de hartslag-sectie)."""
        return [r for r in self.heartbeat if r.state == STATE_DEVIATION]

    @property
    def heartbeat_normal_count(self) -> int:
        return sum(1 for r in self.heartbeat if r.state == STATE_NORMAL)

    @property
    def heartbeat_no_baseline_count(self) -> int:
        return sum(1 for r in self.heartbeat if r.state == STATE_NO_BASELINE)

    @property
    def couplings_by_tenant(self) -> list[TenantCouplings]:
        """Groepeer de platte koppeling-statussen per bakker (alfabetisch)."""
        grouped: dict[int, TenantCouplings] = {}
        for status in self.couplings:
            entry = grouped.setdefault(
                status.tenant_id, TenantCouplings(tenant_name=status.tenant_name)
            )
            entry.statuses.append(status)
        return sorted(grouped.values(), key=lambda t: t.tenant_name)

    @property
    def total_verstuurd(self) -> int:
        return sum(t.totaal_verstuurd for t in self.tenants)

    @property
    def total_bezorgd(self) -> int:
        return sum(t.delivered for t in self.tenants)

    @property
    def total_problemen(self) -> int:
        return sum(t.totaal_problemen for t in self.tenants)

    @property
    def total_dead_letter(self) -> int:
        return sum(t.dead_letter for t in self.tenants)

    @property
    def alles_groen(self) -> bool:
        return self.total_problemen == 0 and self.total_dead_letter == 0


def _classify_fail(fail: dict[str, Any]) -> BounceClassification:
    """Classificeer een ``.values()``-rij uit een fail-query.

    De vier velden worden op twee plekken identiek uitgepakt. Los gehouden zodat
    de ``or ""``-afhandeling niet meetelt in de complexiteit van de digest-bouwer.
    """
    return classify_bounce(
        fail["error_code"] or "",
        fail["error_message"] or "",
        fail["severity"] or "",
        fail["mta_response"] or "",
    )


def _count_sender_block_7d() -> int:
    """Tel de sender-block-bounces (RBL) over de laatste 7 dagen, alle live tenants.

    Eigen, breder venster dan de digest (window_hours) zodat een patroon over de
    week zichtbaar wordt. Telt alleen de ``VERZENDER_GEBLOKKEERD``-categorie, niet
    adres-ongeldig of onbekend; dat is de Mailgun-escalatie-drempel.
    """
    sender_block_start = timezone.now() - timedelta(days=7)
    # tenant-unscoped: operator-digest over alle tenants (cron)
    fails = EmailDeliveryLog.objects.filter(
        LIVE_FK,
        created_at__gte=sender_block_start,
        event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
    ).values("error_code", "error_message", "severity", "mta_response")
    return sum(
        1 for fail in fails if _classify_fail(fail).category == BounceCategory.VERZENDER_GEBLOKKEERD
    )


def build_mail_digest(window_hours: int = 24) -> MailDigestData:
    """Bouw de digest-context op.

    1. Aggregatie per tenant + event_type (delivered / temporary_fail / complained).
    2. Permanent_fail-logs opgehaald om via classify_bounce te splitsen.
    3. Aggregatie van open pre-send dead-letters per tenant (COMMIT_6).
    """
    window_start = timezone.now() - timedelta(hours=window_hours)

    rows: dict[int, TenantDigestRow] = {}

    # Query 1: aggregatie per tenant + event_type op live-tenants.
    aggregate = (
        # tenant-unscoped: operator-digest over alle tenants (cron)
        EmailDeliveryLog.objects.filter(LIVE_FK, created_at__gte=window_start)
        .values("tenant_id", "tenant__name", "event_type")
        .annotate(count=Count("id"))
    )
    for entry in aggregate:
        tenant_id = entry["tenant_id"]
        row = rows.setdefault(
            tenant_id,
            TenantDigestRow(tenant_id=tenant_id, tenant_name=entry["tenant__name"] or ""),
        )
        event_type = entry["event_type"]
        count = entry["count"]
        if event_type == EmailDeliveryLog.EventType.DELIVERED:
            row.delivered = count
        elif event_type == EmailDeliveryLog.EventType.TEMPORARY_FAIL:
            row.temporary = count
        elif event_type == EmailDeliveryLog.EventType.COMPLAINED:
            row.spam = count
        # PERMANENT_FAIL handelen we apart via query 2 (classifier-splitsing).

    # Query 2: permanent fails in het venster om te classificeren.
    # tenant-unscoped: operator-digest over alle tenants (cron)
    permanent_fails = EmailDeliveryLog.objects.filter(
        LIVE_FK,
        created_at__gte=window_start,
        event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
    ).values("tenant_id", "tenant__name", "error_code", "error_message", "severity", "mta_response")

    for fail in permanent_fails:
        tenant_id = fail["tenant_id"]
        row = rows.setdefault(
            tenant_id,
            TenantDigestRow(tenant_id=tenant_id, tenant_name=fail["tenant__name"] or ""),
        )
        classification = _classify_fail(fail)
        if classification.category == BounceCategory.ADRES_ONGELDIG:
            row.adres_ongeldig += 1
        elif classification.category == BounceCategory.VERZENDER_GEBLOKKEERD:
            row.verzender_geblokkeerd += 1
        elif classification.owner == BounceOwner.MADEFLOW:
            # ONBEKEND met MadeFlow-owner -> uitgelicht
            row.onbekend += 1
        else:
            # TIJDELIJK-uit-permanent-fail is een edge case; tel als onbekend
            row.onbekend += 1

    # Query 3: open (onopgeloste) pre-send dead-letters per live-tenant.
    dead_letter_agg = (
        # tenant-unscoped: operator-digest over alle tenants (cron)
        FailedOutboundEmail.objects.filter(LIVE_FK, resolved_at__isnull=True)
        .values("tenant_id", "tenant__name")
        .annotate(count=Count("id"))
    )
    for entry in dead_letter_agg:
        tenant_id = entry["tenant_id"]
        row = rows.setdefault(
            tenant_id,
            TenantDigestRow(tenant_id=tenant_id, tenant_name=entry["tenant__name"] or ""),
        )
        row.dead_letter = entry["count"]

    sorted_rows = sorted(rows.values(), key=lambda r: r.tenant_name)
    problem_rows = sorted(
        (r for r in sorted_rows if r.has_madeflow_problem),
        key=lambda r: (-r.verzender_geblokkeerd, -r.onbekend, r.tenant_name),
    )

    # Voltooi-herinnering: wachtende contante bestellingen per LIVE-tenant (1 query).
    from orders.services.pickup_reminder import overdue_counts_by_live_tenant

    pickup_overdue = sorted(
        (
            PickupOverdueRow(tenant_name=row["tenant__name"] or "", count=row["count"])
            for row in overdue_counts_by_live_tenant()
        ),
        key=lambda r: r.tenant_name,
    )

    return MailDigestData(
        window_hours=window_hours,
        window_start=window_start,
        tenants=sorted_rows,
        problem_tenants=problem_rows,
        couplings=build_integration_health(),
        pickup_overdue=pickup_overdue,
        heartbeat=build_heartbeat(),
        # Dode-man-checks: externe API-calls (geen DB-queries), dus geen invloed op
        # het query-budget. Falen nooit de digest-opbouw in (fail-closed in de checks).
        deadman=[check_sentry_alive(), check_posthog_alive()],
        # Schijfruimte: stdlib-call + 1 SSH naar de Storage Box, geen DB-queries.
        # Beide fail-safe (ONMEETBAAR i.p.v. een exceptie), dus nooit een digest
        # die niet verstuurd wordt omdat de backupserver even niet opneemt.
        disk=build_disk_usage(),
        # Lynis: leest 1 klein bestand uit audit_results/, geen DB-queries, gooit nooit.
        lynis=lynis_voor_digest(),
        sender_block_7d=_count_sender_block_7d(),
        ratings=build_rating_digest(window_start),
        agent_ankers=_agent_ankers(),
    )


def _agent_ankers() -> list[Any]:
    from api.services.agent_anker import ankers_voor_digest

    return ankers_voor_digest()
