"""Het versturen in de nachtelijke melding van de boekingenlijst (ADR-0021 regel 4).

Alleen voor een pakket dat de dagomzet vanaf de lijst verstuurt. Alleen lezen. Wat de mail zegt
volgt de schakelaartabel: staat de koppeling uit of versturen op handmatig, dan één regel met
het aantal wachtende regels; anders per regel wat niet is aangekomen, met staat en reden.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.models import DailyRevenue
from orders.services.accounting_delivery_state import (
    FAILED,
    REFUSED,
    STARTED,
    UNKNOWN,
    brake_on,
    in_other_package_sources,
    moved_sources,
    waiting_entries,
)
from orders.services.accounting_reconnect_gap import gap_days
from orders.services.providers.registry import provider_for, uses_contract

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import AccountingConfig, AccountingEntry

_STATE_NAMES = {FAILED: "mislukt", REFUSED: "geweigerd", UNKNOWN: "onbekend"}
_MAX_REASON = 200


def waiting_to_report(tenant: Tenant) -> dict[int, tuple[AccountingEntry, str]]:
    """Wat wacht, zonder wat niet verstuurd hoeft (nullen: ``out_of_scope``) en zonder wat al in
    een ander pakket staat (pakketwissel, COMMIT_6b)."""
    waiting = waiting_entries(tenant)
    skipped = set(
        DailyRevenue.objects.filter(
            tenant=tenant, pk__in=list(waiting), accounting_sync_status="out_of_scope"
        ).values_list("pk", flat=True)
    ) | in_other_package_sources(tenant, list(waiting))
    return {source: found for source, found in waiting.items() if source not in skipped}


def _why_none_started(config: AccountingConfig, place: tuple[str, str]) -> str:
    """De reden die voor elke regel geldt (inrichting, rem), of leeg."""
    missing = provider_for(config).setup_missing(config)
    if missing:
        return f"de inrichting is niet af ({missing[0]})"
    if brake_on(config.tenant_id, config.provider, place[0]):
        return "de rem staat erop na drie weigeringen in een uur"
    return ""


def _why_rejected(config: AccountingConfig, entry: AccountingEntry) -> str:
    """Waarom deze ene regel geen boeking oplevert, of leeg. Opbouwen roept het pakket niet aan."""
    try:
        provider_for(config).build_list_booking(config, entry)
    except AccountingSyncError as exc:
        return f"de boeking is afgekeurd ({str(exc)[:_MAX_REASON]})"
    return ""


def _last_reason(entry: AccountingEntry) -> str:
    rows = sorted(entry.deliveries.all(), key=lambda r: (r.created_at, r.pk))
    reason = str(rows[-1].reason) if rows else ""
    return reason[:_MAX_REASON]


def _kastelling_lines_alone(tenant: Tenant, config: AccountingConfig) -> list[str]:
    """De tellingen van een pakket dat alleen tellingen vanaf de lijst boekt; de schakelaartabel."""
    from orders.services.accounting_delivery_kastelling import (
        books_tellingen,
        kastelling_lines,
        tellingen_te_versturen,
    )

    if not books_tellingen(config) or not (tenant.accounting_enabled and config.is_active):
        return []
    if config.sync_frequency == "off":
        waiting = tellingen_te_versturen(config, include_refused=True)
        return (
            [f"Versturen staat op handmatig; {len(waiting)} kastellingen wachten."]
            if waiting
            else []
        )
    return kastelling_lines(config)


def delivery_lines(tenant: Tenant, config: AccountingConfig) -> list[str]:
    """De regels over het versturen voor één bakkerij; leeg als er niets te melden is."""
    if not uses_contract(config.provider):
        # Buiten de lijst (Moneybird): alleen de tellingen, de dagomzet gaat via de oude weg.
        return _kastelling_lines_alone(tenant, config)
    provider = provider_for(config)
    if not provider.capabilities.daily_revenue_from_list:
        return []
    waiting = waiting_to_report(tenant)
    if not (tenant.accounting_enabled and config.is_active):
        return [f"De koppeling staat uit; {len(waiting)} regels wachten."] if waiting else []
    if config.sync_frequency == "off":
        if not waiting:
            return []
        return [f"Versturen staat op handmatig; {len(waiting)} regels wachten."]
    place = provider.list_place(config)
    moved = moved_sources(tenant.pk, config.provider, *place)
    lines = [
        f"Dagomzet {source}: de laatste poging ging naar een administratie of dagboek dat niet "
        "meer is ingesteld; verklaar hem met boeking_verklaren."
        for source in moved
    ]
    # Dagen van tussendoor zijn geen fout van MadeFlow: één regel, zoals de mockup belooft (6l).
    gap = set(gap_days(config).values_list("pk", flat=True)) & set(waiting)
    if gap:
        lines.append(f"{len(gap)} dagen van tussendoor wachten op de bakker (opnieuw gekoppeld).")
    for_all: str | None = None
    for source, (entry, state) in sorted(waiting.items()):
        if source in moved or source in gap or state == STARTED:
            continue
        if state == "":
            if for_all is None:
                for_all = _why_none_started(config, place)
            reason = for_all or _why_rejected(config, entry) or "er is nog geen poging gedaan"
            lines.append(f"Dagomzet {source} is nog niet verstuurd: {reason}.")
        else:
            lines.append(
                f"Dagomzet {source} is niet aangekomen ({_STATE_NAMES.get(state, state)}): "
                f"{_last_reason(entry)}"
            )
    from orders.services.accounting_delivery_kastelling import kastelling_lines

    lines.extend(kastelling_lines(config))
    # Optioneel per pakket: fouten in de aanroepen van vandaag (SnelStart, voor de certificering).
    usage = getattr(provider, "usage_line", None)
    if usage is not None:
        line = usage(config, timezone.localdate())
        if line:
            lines.append(line)
    return lines
