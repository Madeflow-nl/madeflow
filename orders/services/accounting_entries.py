"""De schrijfdeur van de boekingenlijst (ADR-0021, regel 1 tot en met 3).

``record_entry`` legt een dagomzet of correctie vast als regel; ``withdraw_entry`` trekt
de regel van een verdwenen dagomzet in. Niets anders schrijft een boekingsregel. De
veldenlijst hieronder is de enige bron voor de inhoud en de vingerafdruk.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.db.models import Q

from core.constants import (
    COUNTER_PAYMENT_METHODS,
    GIFT_VOUCHER_LEDGER_CATEGORY,
    GIFT_VOUCHER_METHOD,
)
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry, DailyRevenue

if TYPE_CHECKING:
    from datetime import date

    from core.models import Tenant

logger = logging.getLogger(__name__)

# De boekgroepen die de dagomzet maakt (``_boekmethode`` in daily_revenue.py).
BOOKING_GROUPS: tuple[str, ...] = (
    *COUNTER_PAYMENT_METHODS,
    "ccv",
    GIFT_VOUCHER_METHOD,
    "bitcoin",
    "mollie",
)
# "Afrekenen bij afhalen" is een besteloptie, geen betaalmiddel. Een dagrij zonder betaalde
# betaling draagt die waarde nog (oudere bestellingen); de regel legt hem vast als online, zoals
# de boeking in het pakket hem al boekt (besluit eigenaar 24 nov 2026).
GROUP_FOR_METHOD: dict[str, str] = {"cod": "mollie"}
FIELD_VERSION = 1

CREATED = "created"
REPLACED = "replaced"
UNCHANGED = "unchanged"
OUT_OF_SCOPE = "out_of_scope"
MISSING = "missing"
CHANGED_WHILE_LOCKED = "changed_while_locked"
WITHDRAWN = "withdrawn"
GONE_WHILE_LOCKED = "gone_while_locked"
ERROR = "error"

_CENT = Decimal("0.01")
_RATE = Decimal("0.0001")
_ZERO = Decimal("0.00")


class EntryContentError(Exception):
    """De dagomzet-rij is niet als regel vast te leggen (lege of onleesbare verdeling)."""


@dataclass(frozen=True)
class EntryResult:
    """Wat er gebeurde. ``entry`` is de geldende regel, of bij een bron die vastligt de regel
    die vastligt; ``reason`` is alleen gevuld bij ``ERROR``."""

    entry: AccountingEntry | None
    outcome: str
    reason: str = ""


def _amount(value: Any) -> Decimal:
    try:
        return Decimal(str(value)).quantize(_CENT)
    except (InvalidOperation, ValueError) as exc:
        raise EntryContentError(f"onleesbaar bedrag: {value!r}") from exc


def _content_v1(row: DailyRevenue) -> dict[str, Any]:
    """Versie 1: per rubriek en tarief grondslag, btw en inclusief; per boekgroep het bedrag."""
    lines: dict[tuple[str, Decimal], list[Decimal]] = defaultdict(lambda: [_ZERO, _ZERO])
    # Per boekgroep, en bij contant uit een andere la ook per la (PLAN_KASLADES COMMIT_4).
    payments: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    try:
        for item in row.ledger_vat_breakdown or []:
            key = (str(item["ledger_category"]), Decimal(str(item["rate"])).quantize(_RATE))
            lines[key][0] += _amount(item["base"])
            lines[key][1] += _amount(item["amount"])
        for item in row.payment_breakdown or []:
            method = str(item["method"])
            la = str(item.get("kaslade") or "")
            payments[(GROUP_FOR_METHOD.get(method, method), la)] += _amount(item["amount"])
    except (KeyError, TypeError, InvalidOperation) as exc:
        raise EntryContentError(f"onleesbare verdeling: {exc!r}") from exc

    for (category, rate), (_base, vat) in lines.items():
        # Een verkochte cadeaubon is tegoed: btw komt pas bij het inwisselen (COMMIT_22).
        if category == GIFT_VOUCHER_LEDGER_CATEGORY and (rate != 0 or vat != 0):
            raise EntryContentError("verkochte cadeaubon met btw: tegoed heeft geen btw")
    unknown = sorted({group for group, _la in payments} - set(BOOKING_GROUPS))
    if unknown:
        raise EntryContentError(f"betaalwijze buiten de boekgroepen: {', '.join(unknown)}")
    if row.total_incl_vat != 0 and not (lines and payments):
        raise EntryContentError("lege verdeling bij een totaal ongelijk aan nul")
    return {
        "lines": [
            {
                "ledger_category": category,
                "rate": str(rate),
                "base": str(base),
                "vat": str(vat),
                "incl": str(base + vat),
            }
            for (category, rate), (base, vat) in sorted(lines.items())
        ],
        "payments": [
            {"group": group, "amount": str(amount), **({"kaslade": la} if la else {})}
            for (group, la), amount in sorted(payments.items())
        ],
    }


# Veldenlijst per versie. Een bron houdt de versie van zijn eerste regel.
_CONTENT: dict[int, Callable[[DailyRevenue], dict[str, Any]]] = {1: _content_v1}


def _fingerprint(fields: dict[str, Any]) -> str:
    """Vingerafdruk over een vaste, gesorteerde weergave van precies de velden van de regel."""
    canonical = json.dumps(
        {
            "field_version": fields["field_version"],
            "kind": fields["kind"],
            "revenue_date": fields["revenue_date"].isoformat(),
            "booking_date": fields["booking_date"].isoformat(),
            "location_ref": fields["location_ref"],
            "content": fields["content"],
            "total_incl_vat": str(fields["total_incl_vat"]),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _fields_from_row(row: DailyRevenue, version: int) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "field_version": version,
        "kind": (
            AccountingEntry.KIND_CORRECTION
            if row.is_correction
            else AccountingEntry.KIND_DAILY_REVENUE
        ),
        # Van het model, niet uit to_export_dict(): die bevat alleen de boekdatum.
        "revenue_date": row.date,
        "booking_date": row.effective_booking_date,
        "location_ref": row.location_id,
        "content": _CONTENT[version](row),
        "total_incl_vat": _amount(row.total_incl_vat),
    }
    fields["fingerprint"] = _fingerprint(fields)
    return fields


def _entries(tenant_id: int, source: int) -> Any:
    return AccountingEntry.objects.dagomzet().filter(tenant_id=tenant_id, source=source)


def _locked_entry(tenant_id: int, source: int) -> AccountingEntry | None:
    """De regel waar de eerste verzendpoging aan hangt; ``None`` als de bron nog vrij is."""
    first = (
        AccountingDelivery.objects.dagomzet()
        .filter(tenant_id=tenant_id, entry__source=source)
        .select_related("entry")
        .order_by("created_at", "pk")
        .first()
    )
    return first.entry if first else None


# Uitkomsten van "ligt vast" (ADR-0021): mag deze dagomzet nog herberekend worden?
HOLD_FIXED = "fixed"
HOLD_FREE = "free"
HOLD_UNDECIDED = "undecided"
# "Zelf boeken" ligt ook vast: een late wijziging wordt een correctie, ook "zelf boeken" (6f).
_FIXED_STATUSES = ("synced", "failed_permanent", "self_booked")
_FREE_STATUSES = ("pending", "failed", OUT_OF_SCOPE)


@dataclass(frozen=True)
class RevenueHold:
    """De dagomzet-rij onder het slot en wat ermee mag; ``row`` is None als hij weg is."""

    state: str
    row: DailyRevenue | None


def daily_revenue_hold_state(row: DailyRevenue) -> str:
    """Lees de boekingsgrens zonder de dagomzet te wijzigen."""
    if row.accounting_sync_status in _FIXED_STATUSES or _locked_entry(row.tenant_id, row.pk):
        return HOLD_FIXED
    if row.accounting_sync_status in _FREE_STATUSES:
        return HOLD_FREE
    return HOLD_UNDECIDED


@contextmanager
def hold_daily_revenue(daily_revenue_id: int, tenant_id: int) -> Iterator[RevenueHold]:
    """Ligt deze dagomzet vast? Eén antwoord voor herberekenen, annuleren en regels wijzigen.

    Opent zelf een transactie, neemt het slot op de rij en leest hem daaronder opnieuw; wat de
    aanroeper met het antwoord doet valt binnen dezelfde transactie. Vast: er bestaat een
    verzendpoging (eerst getoetst, ook als die mislukte) of de status is geboekt of "zelf boeken". Vrij:
    ``pending``, ``failed`` of buiten de koppeling; die laatste doet weer mee en gaat naar
    ``pending``. Elke andere status is onbeslist: de aanroeper doet wat hij altijd deed.
    """
    # audit: geen gebruikersactie - de aanroeper legt de handeling op de bestelling vast
    with transaction.atomic():
        row = (
            DailyRevenue.objects.select_for_update()
            .filter(pk=daily_revenue_id, tenant_id=tenant_id)
            .first()
        )
        if row is None:
            yield RevenueHold(HOLD_UNDECIDED, None)
            return
        state = daily_revenue_hold_state(row)
        if state == HOLD_FREE and row.accounting_sync_status == OUT_OF_SCOPE:
            row.accounting_sync_status = "pending"
            row.save(update_fields=["accounting_sync_status", "updated_at"])
        yield RevenueHold(state, row)


def lock_daily_revenues(daily_revenue_ids: Iterable[int | None]) -> None:
    """Neem meer dagomzet-rijen op slot, altijd in oplopende volgorde van id (geen kruisslot)."""
    ids = sorted({pk for pk in daily_revenue_ids if pk})
    if ids:
        # tenant-unscoped: ids komen van bestellingen die de aanroeper al op slot heeft
        list(DailyRevenue.objects.select_for_update().filter(pk__in=ids).order_by("pk"))


def record_entry(daily_revenue: DailyRevenue) -> EntryResult:
    """Leg een dagomzet of correctie vast als boekingsregel.

    Neemt zelf het slot op de dagomzet-rij en leest de rij en haar pogingen daaronder
    opnieuw. Zelfde vingerafdruk als de geldende regel: niets. Andere vingerafdruk: een
    nieuwe regel met het volgende volgnummer, tenzij de bron vastligt (er is een
    verzendpoging); dan komt er geen regel en is de uitkomst ``CHANGED_WHILE_LOCKED``.
    """
    # audit: geen gebruikersactie - de lijst schrijft mee met wat de dagomzet al vastlegde
    with transaction.atomic():
        row = (
            DailyRevenue.objects.select_for_update()
            .filter(pk=daily_revenue.pk, tenant_id=daily_revenue.tenant_id)
            .first()
        )
        if row is None:
            return EntryResult(None, MISSING)
        config = AccountingConfig.objects.filter(tenant_id=row.tenant_id).first()
        if (
            config is None
            or config.list_from is None
            or row.effective_booking_date < config.list_from
        ):
            return EntryResult(None, OUT_OF_SCOPE)

        current = _entries(row.tenant_id, row.pk).order_by("-sequence").first()
        first = _entries(row.tenant_id, row.pk).order_by("sequence").first()
        version = first.field_version if first else FIELD_VERSION
        try:
            fields = _fields_from_row(row, version)
        except EntryContentError as exc:
            return EntryResult(current, ERROR, str(exc))

        if current and not current.withdrawn and current.fingerprint == fields["fingerprint"]:
            return EntryResult(current, UNCHANGED)
        locked = _locked_entry(row.tenant_id, row.pk)
        if locked is not None:
            return EntryResult(locked, CHANGED_WHILE_LOCKED)
        try:
            with transaction.atomic():
                entry = AccountingEntry.objects.create(
                    tenant_id=row.tenant_id,
                    source=row.pk,
                    sequence=current.sequence + 1 if current else 1,
                    **fields,
                )
        except IntegrityError:
            # Een gelijktijdige aanroep schreef dit volgnummer al; de unieke sleutel hield ons tegen.
            winner = _entries(row.tenant_id, row.pk).order_by("-sequence").first()
            if winner and winner.fingerprint == fields["fingerprint"]:
                return EntryResult(winner, UNCHANGED)
            return EntryResult(winner, ERROR, "gelijktijdig vastgelegd met een andere inhoud")
        return EntryResult(entry, REPLACED if current else CREATED)


def withdraw_entry(tenant: Tenant, source: int) -> EntryResult:
    """Trek de regel in van een dagomzet-rij die niet meer bestaat.

    Zonder verzendpoging komt er een intrekregel (volgend volgnummer, bedragen nul). Met
    een poging is het een fout (``GONE_WHILE_LOCKED``) en komt er geen regel.
    """
    # audit: geen gebruikersactie - de lijst volgt een dagomzet-rij die verdwenen is
    with transaction.atomic():
        current = _entries(tenant.pk, source).select_for_update().order_by("-sequence").first()
        if current is None:
            return EntryResult(None, MISSING)
        if current.withdrawn:
            return EntryResult(current, UNCHANGED)
        if DailyRevenue.objects.filter(tenant_id=tenant.pk, pk=source).exists():
            return EntryResult(current, ERROR, "de dagomzet-rij bestaat nog")
        locked = _locked_entry(tenant.pk, source)
        if locked is not None:
            return EntryResult(locked, GONE_WHILE_LOCKED)
        fields: dict[str, Any] = {
            "field_version": current.field_version,
            "kind": current.kind,
            "revenue_date": current.revenue_date,
            "booking_date": current.booking_date,
            "location_ref": current.location_ref,
            "content": {"lines": [], "payments": []},
            "total_incl_vat": _ZERO,
        }
        try:
            with transaction.atomic():
                entry = AccountingEntry.objects.create(
                    tenant_id=tenant.pk,
                    source=source,
                    sequence=current.sequence + 1,
                    withdrawn=True,
                    fingerprint=_fingerprint(fields),
                    **fields,
                )
        except IntegrityError:
            # Een gelijktijdige aanroep trok de regel al in.
            winner = _entries(tenant.pk, source).order_by("-sequence").first()
            if winner and winner.withdrawn:
                return EntryResult(winner, UNCHANGED)
            return EntryResult(winner, ERROR, "gelijktijdig vastgelegd met een andere inhoud")
        return EntryResult(entry, WITHDRAWN)


@dataclass
class CaptureResult:
    """Wat het vangnet voor één bakkerij deed. ``problems``: (bron, uitkomst, reden)."""

    active: bool = False
    rows: int = 0
    recorded: int = 0
    withdrawn: int = 0
    problems: list[tuple[int, str, str]] = field(default_factory=list)


def capture_entries(tenant: Tenant) -> CaptureResult:
    """Het vangnet: elke dagomzet-rij vanaf de ingangsdatum heeft daarna een regel.

    Loopt over alle rijen met een boekdatum vanaf ``list_from``, zonder bovengrens, en
    daarna omgekeerd: een geldende regel waarvan de rij niet meer bestaat wordt ingetrokken.
    Los van de schakelaars van de koppeling. Een fout bij één rij stopt de rest niet.
    """
    # audit: geen gebruikersactie - nachtelijk vangnet van de boekingenlijst
    result = CaptureResult()
    config = AccountingConfig.objects.filter(tenant=tenant).first()
    if config is None or config.list_from is None:
        return result
    result.active = True
    rows = DailyRevenue.objects.filter(tenant=tenant).filter(
        Q(booking_date__gte=config.list_from)
        | Q(booking_date__isnull=True, date__gte=config.list_from)
    )
    for row in rows.order_by("pk"):
        result.rows += 1
        _capture_one(result, row.pk, lambda row=row: record_entry(row))  # type: ignore[misc]
    sources = set(
        AccountingEntry.objects.dagomzet()
        .filter(tenant=tenant)
        .values_list("source", flat=True)
        .distinct()
    )
    # Pas hierna lezen welke rijen bestaan: een rij die tijdens het vangnet ontstond en al een
    # regel kreeg, mag niet als verdwenen gelden.
    existing = set(DailyRevenue.objects.filter(tenant=tenant).values_list("pk", flat=True))
    for source in sorted(sources - existing):
        _capture_one(result, source, lambda source=source: withdraw_entry(tenant, source))  # type: ignore[misc]
    return result


def _capture_one(result: CaptureResult, source: int, action: Callable[[], EntryResult]) -> None:
    try:
        with transaction.atomic():
            outcome = action()
    except Exception as exc:
        logger.exception("accounting_list_capture_failed", extra={"source": source})
        result.problems.append((source, ERROR, repr(exc)))
        return
    if outcome.outcome in (CREATED, REPLACED):
        result.recorded += 1
    elif outcome.outcome == WITHDRAWN:
        result.withdrawn += 1
    elif outcome.outcome in (ERROR, CHANGED_WHILE_LOCKED, GONE_WHILE_LOCKED):
        result.problems.append((source, outcome.outcome, outcome.reason))


class ListStartRefused(Exception):
    """De ingangsdatum kan niet (meer) gezet worden."""


def start_list(tenant: Tenant, list_from: date) -> AccountingConfig:
    """Zet de ingangsdatum van de boekingenlijst; weigert zodra er een regel bestaat."""
    from core.services.activity_log import log_activity

    with transaction.atomic():
        config: AccountingConfig | None = (
            AccountingConfig.objects.select_for_update().filter(tenant=tenant).first()
        )
        if config is None:
            raise ListStartRefused("Deze bakkerij heeft geen boekhoudinstelling.")
        if AccountingEntry.objects.dagomzet().filter(tenant=tenant).exists():
            raise ListStartRefused("Er bestaat al een boekingsregel; de ingangsdatum ligt vast.")
        old = config.list_from
        config.list_from = list_from
        config.save(update_fields=["list_from", "updated_at"])
        log_activity(
            tenant=tenant,
            actor=None,
            action="accounting_list_started",
            target_type="accounting_config",
            target_id=config.pk,
            changes={"list_from": {"old": str(old) if old else None, "new": str(list_from)}},
        )
    return config
