"""De afspraak die elk boekhoudpakket invult (ADR-0022).

Vorm, geen gedeelde logica. Wat een pakket niet kan staat in ``Capabilities``; de gedeelde
laag vraagt dat eerst en behandelt "niet ondersteund" nooit als "klopt".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

# Stappen van de inrichtkaart, in vaste volgorde. Een pakket noemt de stappen die het nodig heeft.
STEP_ADMINISTRATION = "administration"
STEP_START_DATE = "start_date"
STEP_JOURNALS = "journals"
STEP_VAT = "vat"
STEP_PAYMENT_ACCOUNTS = "payment_accounts"
SETUP_STEPS = (
    STEP_ADMINISTRATION,
    STEP_START_DATE,
    STEP_JOURNALS,
    STEP_VAT,
    STEP_PAYMENT_ACCOUNTS,
)


@dataclass(frozen=True)
class Capabilities:
    """Wat dit pakket kan. Alles staat uit tot het gebouwd en bewezen is."""

    setup_steps: tuple[str, ...] = ()
    # De ingangsdatum van de boekingenlijst is altijd de startdatum van de koppeling
    # (ADR-0021 regel 3): voor een pakket dat vanaf de lijst verstuurt.
    list_from_start: bool = False
    # Verstuurt de dagomzet vanaf de boekingenlijst, met verzendpogingen (ADR-0021 regel 4).
    # Voor zo'n pakket staat de oude verzendtak uit.
    daily_revenue_from_list: bool = False
    # Boekt facturen en creditnota's. Uit: een factuur blijft wachten, zonder poging of fout.
    invoices: bool = False
    # Leest de boekingen van de lijst terug uit het pakket (ADR-0021, aanvulling 26 nov 2026).
    read_back: bool = False
    # Eindtoets per maand in de nachtketen, met de uitkomst op de controlepagina.
    month_check: bool = False
    invoice_payments: bool = False
    open_invoices: bool = False
    unprocessed: bool = False


@dataclass(frozen=True)
class ListBooking:
    """Een boeking zoals hij uit een boekingsregel en de inrichting is opgebouwd.

    ``amounts`` is wat er te vergelijken valt met een boeking die al in het pakket staat: per
    btw-code het bedrag inclusief btw en per betaalrekening het bedrag. ``payload`` is van het
    pakket zelf en wordt door de gedeelde laag niet gelezen.
    """

    administration: str
    journal: str
    number: int
    booking_date: date
    amounts: dict[str, Decimal]
    payload: Any = field(default=None, compare=False)
    # Per tarief de btw-code waarmee verstuurd is; voor de eindtoets (snapshot), niet vergeleken.
    vat_codes: dict[str, str] = field(default_factory=dict, compare=False)
    # Het boekstuknummer zoals de bakker het in het pakket ziet (SnelStart: "MF12"); leeg = het
    # getal zelf. Voor de vraag "staat erin?" bij ontkoppelen (koude blik 6h), niet vergeleken.
    label: str = field(default="", compare=False)

    @property
    def empty(self) -> bool:
        return not any(self.amounts.values())


@dataclass(frozen=True)
class FoundBooking:
    """Een boeking die al in het pakket staat, in dezelfde vergelijkbare vorm."""

    reference: str
    booking_date: date
    amounts: dict[str, Decimal]


class DeliveryRefused(Exception):
    """Het pakket antwoordde en nam de aanroep niet aan. ``access_denied``: geen toegang."""

    def __init__(self, message: str, *, access_denied: bool = False) -> None:
        super().__init__(message)
        self.access_denied = access_denied


class DeliveryNotSent(Exception):
    """Aantoonbaar niet verstuurd: token, onderhoudsvenster, limiet, of het opzoeken faalde.

    ``rate_limited``: het pakket weigerde wegens te veel aanroepen. De run stopt dan; elke
    volgende aanroep zou dezelfde weigering geven en telt bij het pakket als fout.
    """

    def __init__(self, message: str = "", *, rate_limited: bool = False) -> None:
        super().__init__(message)
        self.rate_limited = rate_limited


class DeliveryNoAnswer(Exception):
    """Verstuurd zonder inhoudelijk antwoord: time-out, verbroken verbinding, lege serverfout."""


@runtime_checkable
class AccountingProvider(Protocol):
    name: str
    capabilities: Capabilities

    def push_daily_revenue(self, config: Any, export: dict[str, Any]) -> str: ...

    def push_invoice(self, config: Any, export: dict[str, Any]) -> str: ...

    def push_credit_note(
        self, config: Any, export: dict[str, Any], original_external_id: str
    ) -> str: ...

    def push_invoice_payment(self, config: Any, payment: dict[str, Any]) -> str: ...

    def setup_lists(self, config: Any) -> dict[str, list[dict[str, Any]]]: ...

    def validate_setup(self, config: Any, setup: dict[str, Any]) -> list[str]: ...

    def setup_missing(self, config: Any) -> list[str]: ...

    def setup_state(self, config: Any) -> dict[str, Any]: ...

    def save_setup(self, config: Any, setup: dict[str, Any]) -> None: ...

    def read_back(self, config: Any) -> list[str]:
        """Lees de administratie terug (ADR-0021, aanvulling 26 nov 2026); leeg: niets te melden.

        Anders regels voor de nachtelijke melding: waarom (een deel) niet is teruggelezen.
        Bevindingen over boekingen staan in de terugleesrijen, niet in de uitkomst.
        """
        ...

    def check_months(self, config: Any, today: date) -> list[str]:
        """Eindtoets voor vorige en lopende maand, opgeslagen; regels voor de beheermail."""
        ...

    def paid_invoice_ids(self, config: Any, external_ids: Sequence[str]) -> set[str]:
        """Welke van deze facturen (kenmerk in het pakket) zijn daar aantoonbaar volledig betaald."""
        ...

    def unprocessed_count(self, config: Any) -> int: ...

    def list_place(self, config: Any) -> tuple[str, str]:
        """Administratie en dagboek waar de dagomzet nu heen gaat; leeg als het niet is ingesteld."""
        ...

    def build_list_booking(self, config: Any, entry: Any) -> ListBooking: ...

    def find_list_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None: ...

    def post_list_booking(self, config: Any, booking: ListBooking) -> str: ...
