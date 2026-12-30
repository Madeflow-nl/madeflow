"""Exact Online als invulling van de afspraak per pakket (ADR-0022).

Dun: elke functie verwijst naar de module die het werk doet. Wat nog niet gebouwd is staat
uit in ``capabilities`` en weigert met een duidelijke fout als het toch wordt aangeroepen.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_facts import SetupFacts, setup_facts
from orders.services.providers import exact_client as client
from orders.services.providers import (
    exact_daily_revenue,
    exact_invoices,
    exact_payments,
    exact_readback,
    exact_setup,
)
from orders.services.providers.contract import (
    SETUP_STEPS,
    Capabilities,
    FoundBooking,
    ListBooking,
)


def _not_supported(what: str) -> AccountingSyncError:
    return AccountingSyncError(f"Exact Online: {what} wordt nog niet ondersteund")


def _bitcoin(config: Any) -> bool:
    return bool(getattr(config.tenant, "bitcoin_enabled", False))


def _facts(config: Any) -> SetupFacts:
    return setup_facts(config.tenant)


class ExactProvider:
    name = "exact"
    # ``invoices`` aan sinds de proef met de factuurvorm (30 nov 2026): bedrag inclusief met
    # de inclusief-code en ons eigen btw-bedrag boekt precies de factuur.
    capabilities = Capabilities(
        setup_steps=SETUP_STEPS,
        list_from_start=True,
        daily_revenue_from_list=True,
        read_back=True,
        month_check=True,
        invoices=True,
        # Ontvangsten op facturen (COMMIT_12c). Ze wachten tot hun factuur in Exact staat, dus
        # zolang ``invoices`` uit staat boekt dit niets.
        invoice_payments=True,
        # Betaald per bank ophalen (COMMIT_15).
        open_invoices=True,
    )

    def push_daily_revenue(self, config: Any, export: dict[str, Any]) -> str:
        # De dagomzet gaat uitsluitend vanaf de boekingenlijst (ADR-0021 regel 4).
        raise _not_supported("de dagomzet buiten de boekingenlijst om boeken")

    def push_invoice(self, config: Any, export: dict[str, Any]) -> str:
        return exact_invoices.push_invoice(config, export)

    def push_credit_note(
        self, config: Any, export: dict[str, Any], original_external_id: str
    ) -> str:
        return exact_invoices.push_credit_note(config, export, original_external_id)

    def push_invoice_payment(self, config: Any, payment: dict[str, Any]) -> str:
        return exact_payments.push_receipt(config, payment)

    def setup_lists(self, config: Any) -> dict[str, list[dict[str, Any]]]:
        return exact_setup.fetch_lists(config)

    def validate_setup(self, config: Any, setup: dict[str, Any]) -> list[str]:
        return exact_setup.validate_setup(
            config, setup, bitcoin=_bitcoin(config), facts=_facts(config)
        )

    def setup_missing(self, config: Any) -> list[str]:
        missing = exact_setup.setup_missing(config, bitcoin=_bitcoin(config), facts=_facts(config))
        if getattr(config, "books_from", None) is None:
            # Exact is altijd een nieuwe koppeling: zonder startdatum zou een oude dag
            # alsnog in deze administratie kunnen belanden.
            missing.insert(0, "Kies vanaf welke datum MadeFlow boekt.")
        if getattr(config, "approval_pending", False) is True:
            # Gekoppeld door de boekhouder: alles wacht tot de eigenaar bevestigt (V6).
            missing.insert(0, client.APPROVAL_PENDING)
        return missing

    def setup_state(self, config: Any) -> dict[str, Any]:
        return exact_setup.setup_state(config, bitcoin=_bitcoin(config), facts=_facts(config))

    def save_setup(self, config: Any, setup: dict[str, Any]) -> None:
        exact_setup.save_setup(config, setup, bitcoin=_bitcoin(config), facts=_facts(config))

    def read_back(self, config: Any) -> list[str]:
        result = exact_readback.read_back(config)
        lines = list(result.skipped)
        if result.not_read:
            lines.append(f"Niet (volledig) teruggelezen: {result.not_read}.")
        return lines

    def check_months(self, config: Any, today: date) -> list[str]:
        # Laat geladen: de eindtoets leunt op de nachtmail, die het register van stekkers laadt.
        from orders.services.providers import exact_month_check

        return exact_month_check.run_month_checks(config, today)

    def paid_invoice_ids(self, config: Any, external_ids: Sequence[str]) -> set[str]:
        # Betaald per bank: afgeletterd in Exact (COMMIT_15, spike-toets A).
        from orders.services.providers import exact_paid

        return exact_paid.fully_paid_entry_ids(config, external_ids)

    def unprocessed_count(self, config: Any) -> int:
        raise _not_supported("onverwerkte boekingen tellen")

    # Versturen vanaf de boekingenlijst (ADR-0021 regel 4).
    def list_place(self, config: Any) -> tuple[str, str]:
        division = str((config.credentials or {}).get("division") or "")
        journal = str(exact_setup.current_setup(config).get("revenue_journal") or "")
        return division, journal

    def build_list_booking(self, config: Any, entry: Any) -> ListBooking:
        return exact_daily_revenue.build_list_booking(config, entry)

    def find_list_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        return exact_daily_revenue.find_list_booking(config, booking)

    def post_list_booking(self, config: Any, booking: ListBooking) -> str:
        return exact_daily_revenue.post_list_booking(config, booking)

    # Kastellingen: afdracht en kasverschil (PLAN_KASLADES 6e).
    def cash_count_setup_missing(self, config: Any) -> list[str]:
        from orders.services.providers import exact_kastelling

        missing = exact_kastelling.setup_missing(config)
        if getattr(config, "approval_pending", False) is True:
            missing.insert(0, client.APPROVAL_PENDING)
        return missing

    def build_cash_count_booking(self, config: Any, entry: Any) -> ListBooking:
        from orders.services.providers import exact_kastelling

        return exact_kastelling.build(config, entry)

    def find_cash_count_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        from orders.services.providers import exact_kastelling

        return exact_kastelling.find(config, booking)

    def post_cash_count_booking(self, config: Any, booking: ListBooking) -> str:
        from orders.services.providers import exact_kastelling

        return exact_kastelling.post(config, booking)
