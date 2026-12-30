"""De inrichtkaart van een boekhoudkoppeling: wat het scherm toont (ADR-0022).

De kaart is voor elk pakket dezelfde; het pakket levert de keuzelijsten. Pakketten die de
afspraak nog niet invullen (Moneybird, SnelStart) hebben geen kaart en houden hun eigen scherm.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from orders.services.accounting_readback_notice import readback_card
from orders.services.accounting_reconnect_gap import gap_card
from orders.services.providers.registry import provider_for, uses_contract

if TYPE_CHECKING:
    from orders.models import AccountingConfig

MONTHS_BACK = 12
MONTHS_AHEAD = 12


def books_from_options(today: date) -> list[date]:
    """De 1e van elke maand, van een jaar terug tot een jaar vooruit."""
    first = date(today.year, today.month, 1)
    options: list[date] = []
    for offset in range(-MONTHS_BACK, MONTHS_AHEAD + 1):
        index = first.year * 12 + (first.month - 1) + offset
        options.append(date(index // 12, index % 12 + 1, 1))
    return options


def _apply_draft(card: dict[str, Any], draft: dict[str, str]) -> None:
    """Zet de keuzes van een geweigerde opslag terug in de kaart, zodat niets opnieuw hoeft."""
    try:
        card["books_from"] = date.fromisoformat(draft.get("books_from", ""))
    except ValueError:
        pass
    for key in ("revenue_journal", "receipts_journal", "sales_journal"):
        card[key] = draft.get(key, card.get(key, ""))
    for row in card.get("vat_rows", []):
        row["vat_code"] = draft.get(f"vat_code_{row['field']}", row["vat_code"])
        row["revenue_account"] = draft.get(f"revenue_{row['field']}", row["revenue_account"])
    for row in card.get("payment_rows", []):
        row["value"] = draft.get(f"pay_{row['role']}", row["value"])
    tip = card.get("tip_row")
    if tip:
        tip["account"] = draft.get("tip_account", tip["account"])
        tip["vat_code"] = draft.get("tip_vat_code", tip["vat_code"])


def setup_card(
    config: AccountingConfig | None, draft: dict[str, str] | None = None
) -> dict[str, Any] | None:
    """De gegevens voor de inrichtkaart, of None als dit pakket er geen heeft.

    ``draft`` zijn de keuzes van een zojuist geweigerde opslag; die blijven in beeld.
    """
    if config is None or not config.is_active or not uses_contract(config.provider):
        return None
    provider = provider_for(config)
    if not provider.capabilities.setup_steps:
        return None
    missing = provider.setup_missing(config)
    options = books_from_options(timezone.localdate())
    if config.books_from and config.books_from not in options:
        options = sorted([*options, config.books_from])
    creds = config.credentials or {}
    card = {
        "provider_label": config.get_provider_display(),
        "division_name": creds.get("division_name", ""),
        "division_code": creds.get("division", ""),
        "books_from": config.books_from,
        "books_from_options": options,
        "missing": missing,
        "missing_count": len(missing),
        "complete": not missing,
        **provider.setup_state(config),
        **readback_card(config),
        **gap_card(config),
    }
    if draft:
        _apply_draft(card, draft)
    return card
