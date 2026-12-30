"""SnelStart als invulling van de afspraak per pakket (ADR-0022).

Dun: elke functie verwijst naar de module die het werk doet. De dagomzet gaat uitsluitend
vanaf de boekingenlijst (kasboeking, docs/plans/PLAN_SNELSTART_LIJST.md). Facturen en creditnota's
gaan als verkoopboeking via ``snelstart_invoices`` (PLAN_SNELSTART_FACTUREN, proef op de
testadministratie 30 nov 2026). Ontvangsten als memoriaalboeking via ``snelstart_payments``
(PLAN_SNELSTART_ONTVANGSTEN, proef op de testadministratie 30 nov 2026). De pdf gaat als document
mee via ``snelstart_documents`` (PLAN_SNELSTART_PDF_EN_TERUGLEZEN).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_facts import SetupFacts, setup_facts
from orders.services.providers import (
    snelstart_calls,
    snelstart_daily_revenue,
    snelstart_documents,
    snelstart_invoices,
    snelstart_payments,
    snelstart_setup,
)
from orders.services.providers.contract import (
    STEP_ADMINISTRATION,
    STEP_JOURNALS,
    STEP_PAYMENT_ACCOUNTS,
    STEP_START_DATE,
    STEP_VAT,
    Capabilities,
    FoundBooking,
    ListBooking,
)


def _not_supported(what: str) -> AccountingSyncError:
    return AccountingSyncError(f"SnelStart: {what} wordt nog niet ondersteund")


def _bitcoin(config: Any) -> bool:
    return bool(getattr(config.tenant, "bitcoin_enabled", False))


def _facts(config: Any) -> SetupFacts:
    return setup_facts(config.tenant)


class SnelStartProvider:
    name = "snelstart"
    capabilities = Capabilities(
        setup_steps=(
            STEP_ADMINISTRATION,
            STEP_START_DATE,
            STEP_JOURNALS,
            STEP_VAT,
            STEP_PAYMENT_ACCOUNTS,
        ),
        list_from_start=True,
        daily_revenue_from_list=True,
        invoices=True,
        invoice_payments=True,
        month_check=True,
    )

    def push_daily_revenue(self, config: Any, export: dict[str, Any]) -> str:
        raise _not_supported("de dagomzet buiten de boekingenlijst om boeken")

    def push_invoice(self, config: Any, export: dict[str, Any]) -> str:
        reference = snelstart_invoices.push_invoice(config, export)
        return snelstart_documents.push_with_pdf(config, export, reference)

    def push_credit_note(
        self, config: Any, export: dict[str, Any], original_external_id: str
    ) -> str:
        reference = snelstart_invoices.push_credit_note(config, export, original_external_id)
        return snelstart_documents.push_with_pdf(config, export, reference)

    def push_invoice_payment(self, config: Any, payment: dict[str, Any]) -> str:
        return snelstart_payments.push_receipt(config, payment)

    def setup_lists(self, config: Any) -> dict[str, list[dict[str, Any]]]:
        return snelstart_setup.fetch_lists(config)

    def validate_setup(self, config: Any, setup: dict[str, Any]) -> list[str]:
        return snelstart_setup.validate_setup(
            config, setup, bitcoin=_bitcoin(config), facts=_facts(config)
        )

    def setup_missing(self, config: Any) -> list[str]:
        missing = snelstart_setup.setup_missing(
            config, bitcoin=_bitcoin(config), facts=_facts(config)
        )
        if not str((config.credentials or {}).get("selected_admin_id") or ""):
            missing.insert(0, "Kies de SnelStart-administratie.")
        if getattr(config, "books_from", None) is None:
            missing.insert(0, "Kies vanaf welke datum MadeFlow boekt.")
        return missing

    def setup_state(self, config: Any) -> dict[str, Any]:
        return snelstart_setup.setup_state(config, bitcoin=_bitcoin(config), facts=_facts(config))

    def save_setup(self, config: Any, setup: dict[str, Any]) -> None:
        snelstart_setup.save_setup(config, setup, bitcoin=_bitcoin(config), facts=_facts(config))

    def create_revenue_journal(self, config: Any) -> str:
        raise _not_supported("een dagboek aanmaken (gebruik het kasdagboek)")

    def read_back(self, config: Any) -> list[str]:
        raise _not_supported("teruglezen")

    def check_months(self, config: Any, today: date) -> list[str]:
        # Laat geladen, zoals bij Exact: de eindtoets leunt op de opslag van de controlepagina.
        from orders.services.providers import snelstart_month_check

        return snelstart_month_check.run_month_checks(config, today)

    def paid_invoice_ids(self, config: Any, external_ids: Sequence[str]) -> set[str]:
        raise _not_supported("open facturen ophalen")

    def unprocessed_count(self, config: Any) -> int:
        raise _not_supported("onverwerkte boekingen tellen")

    def list_place(self, config: Any) -> tuple[str, str]:
        admin = str((config.credentials or {}).get("selected_admin_id") or "")
        journal = str(snelstart_setup.current_setup(config).get("revenue_journal") or "")
        return admin, journal

    def build_list_booking(self, config: Any, entry: Any) -> ListBooking:
        return snelstart_daily_revenue.build_list_booking(config, entry)

    def find_list_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        return snelstart_daily_revenue.find_list_booking(config, booking)

    def post_list_booking(self, config: Any, booking: ListBooking) -> str:
        return snelstart_daily_revenue.post_list_booking(config, booking)

    # Kastellingen: afdracht en kasverschil (PLAN_KASLADES 6d).
    def cash_count_setup_missing(self, config: Any) -> list[str]:
        from orders.services.providers import snelstart_kastelling

        return snelstart_kastelling.setup_missing(config)

    def build_cash_count_booking(self, config: Any, entry: Any) -> ListBooking:
        from orders.services.providers import snelstart_kastelling

        return snelstart_kastelling.build(config, entry)

    def find_cash_count_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        from orders.services.providers import snelstart_kastelling

        return snelstart_kastelling.find(config, booking)

    def post_cash_count_booking(self, config: Any, booking: ListBooking) -> str:
        from orders.services.providers import snelstart_kastelling

        return snelstart_kastelling.post(config, booking)

    def usage_line(self, config: Any, day: Any) -> str:
        """Fouten in de aanroepen van deze dag, voor de nachtmail (leeg als alles goed ging)."""
        return snelstart_calls.error_line(config.tenant_id, day)
