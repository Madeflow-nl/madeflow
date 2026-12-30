"""Het stappencontract van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, ADR-0022 regel 5).

De wizard kent geen pakketnamen. Elk pakket levert een inrichtingsstekker (``SetupPlug``) die
zegt welke stappen en velden het nodig heeft, welke opties er zijn en wat het voorstelt. De
wizard zet de stappen in een vaste volgorde en zet "pakket" en "controleren" er zelf omheen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol, runtime_checkable

from orders.services.accounting_setup_facts import SetupFacts

# Stapsoorten in vaste volgorde. Pakket en controleren zijn van de wizard zelf.
STEP_PACKAGE = "package"
STEP_CONNECT = "connect"
STEP_ADMINISTRATION = "administration"
STEP_START_DATE = "start_date"
STEP_JOURNALS = "journals"
STEP_REVENUE_VAT = "revenue_vat"
STEP_MONEY = "money"
STEP_INVOICES = "invoices"
STEP_REVIEW = "review"
# Alleen in de route van de boekhouder, van de wizard zelf: code sturen en wachten (3 dec 2026).
STEP_ACCOUNTANT = "accountant"
ALL_STEP_KINDS = (
    STEP_PACKAGE,
    STEP_CONNECT,
    STEP_ADMINISTRATION,
    STEP_START_DATE,
    STEP_JOURNALS,
    STEP_REVENUE_VAT,
    STEP_MONEY,
    STEP_INVOICES,
    STEP_REVIEW,
)
WIZARD_OWN_STEPS = (STEP_PACKAGE, STEP_REVIEW)
# Zonder deze stappen weet MadeFlow niet waar omzet en geld heen gaan: elk pakket heeft ze.
REQUIRED_PLUG_STEPS = (STEP_CONNECT, STEP_REVENUE_VAT, STEP_MONEY)


# Wie vult het in (keuze eigenaar 3 dec 2026). Zelf is ook wat een oud concept zonder keuze doet.
ROUTE_SELF = "self"
ROUTE_ACCOUNTANT = "accountant"


class SetupPlugError(Exception):
    """De stekker levert iets wat het contract niet toestaat. Fail-closed: geen wizard."""


@dataclass(frozen=True)
class Option:
    """Een keuze uit de lijsten die MadeFlow van het pakket heeft (rekening, dagboek, code)."""

    id: str
    code: str
    name: str
    kind: str = ""


@dataclass(frozen=True)
class Field:
    """Eén vraag binnen een stap. ``kind`` is de soort optie die past (stekker bepaalt de betekenis)."""

    key: str
    label: str
    help: str = ""
    kind: str = ""
    required: bool = True


@dataclass(frozen=True)
class Step:
    kind: str
    fields: tuple[Field, ...] = ()
    required: bool = True
    # Waarom de stap nu niet in te vullen is (lijsten ontbreken); leeg = in orde.
    notice: str = ""
    # Uitleg van het pakket bij deze stap (bijvoorbeeld waarom een memoriaal); leeg = geen.
    intro: str = ""


@dataclass(frozen=True)
class PlugFacts:
    """Wat de stekker over de bakkerij moet weten: fooi, 0%, CCV en of bitcoin aan staat."""

    setup: SetupFacts = field(default_factory=SetupFacts)
    bitcoin: bool = False


@dataclass(frozen=True)
class Suggestion:
    """Het voorstel voor een veld, met de reden die de bakker te zien krijgt."""

    option_id: str
    reason: str


@dataclass(frozen=True)
class RightsReport:
    """Uitkomst van de rechtencontrole bij het koppelen (W2b): wat de gebruiker in het pakket mist.

    ``missing`` is in gewone taal en zonder dubbelen. ``error`` gevuld = niet te lezen; dat is
    nooit "in orde".
    """

    checked_on: str
    missing: tuple[str, ...] = ()
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.missing and not self.error


@dataclass(frozen=True)
class RightsHelp:
    """Wat een ontbrekend recht betekent en waar het in het pakket staat (proef 3 dec 2026)."""

    consequences: tuple[str, ...]
    steps: tuple[str, ...]


@runtime_checkable
class RightsPlug(Protocol):
    """Optioneel: een pakket dat kan zeggen welke rechten de gekoppelde gebruiker mist.

    ``check_rights`` vraagt het pakket en bewaart de uitkomst bij de koppeling; ``rights`` leest
    alleen die bewaarde uitkomst (geen aanroep, ook voor de boekhouderpagina). Zolang er rechten
    ontbreken weigert ``confirm_draft``; ``rights_help`` zegt wat er dan misgaat en waar het staat.
    """

    def check_rights(self, config: Any) -> RightsReport: ...

    def rights(self, config: Any) -> RightsReport | None: ...

    def rights_help(self, report: RightsReport) -> RightsHelp: ...


@dataclass(frozen=True)
class LoginLink:
    label: str
    url: str
    text: str


@dataclass(frozen=True)
class LoginHelp:
    """Wat de login van het pakket moet kunnen en waar je er een krijgt (V4, 3 dec 2026)."""

    links: tuple[LoginLink, ...]
    requirements: tuple[str, ...] = ()


@runtime_checkable
class LoginHelpPlug(Protocol):
    """Optioneel: uitleg vóór het koppelen. Met eisen kan de eigenaar zijn boekhouder erom mailen."""

    def login_help(self) -> LoginHelp: ...


@runtime_checkable
class GuestConnectPlug(Protocol):
    """Optioneel (V6c): de boekhouder koppelt met zijn code, zonder account bij MadeFlow.

    ``authorize_url`` geeft het adres bij het pakket voor een state die bij de uitnodiging en de
    browser hoort; ``connect`` wisselt de code in en koppelt (True = administratie vast).
    Wat zo gekoppeld is staat op slot tot de eigenaar bevestigt; dat regelt de wizard.
    """

    def authorize_url(self, tenant: Any, return_to: str, invite_id: int, secret: str) -> str: ...

    def connect(self, config: Any, code: str, request: Any) -> bool: ...

    def administration_label(self, config: Any) -> str:
        """De gekozen administratie zoals de eigenaar hem herkent (naam en nummer)."""
        ...

    def take_choices(self, config: Any) -> list[dict[str, str]]:
        """Haal de keuzelijst uit de koppeling; daar mag hij niet blijven staan (V6d)."""
        ...

    def choose(self, config: Any, code: str, choices: list[dict[str, str]], request: Any) -> None:
        """Leg de keuze vast; alleen een code uit ``choices``."""
        ...


@runtime_checkable
class PeriodPlug(Protocol):
    """Optioneel: bestaat het boekjaar van de startdatum in het pakket? Leeg = in orde."""

    def year_missing(self, config: Any, day: date) -> str: ...


@runtime_checkable
class ChecklistPlug(Protocol):
    """Optioneel: wat de boekhouder in dit pakket zelf moet doen, voor de inrichtlijst (W10a)."""

    def checklist(
        self, config: Any, answers: dict[str, str], books_from: date | None
    ) -> list[str]: ...


@runtime_checkable
class TipPlug(Protocol):
    """Optioneel: dit pakket kent een eigen rekening voor fooi (W8). Zonder: geen fooischakelaar,
    want dan zou fooi als omzet landen of de sync stoppen (koude blik 2 dec)."""

    def takes_tip(self) -> bool: ...


@runtime_checkable
class SetupPlug(Protocol):
    """Wat een pakket de wizard levert. Lijsten komen uit de cache van de koppeling."""

    def steps(self, config: Any, facts: PlugFacts) -> list[Step]: ...

    def options(self, config: Any, field: Field) -> list[Option]: ...

    def suggest(self, config: Any, field: Field) -> Suggestion | None: ...

    def fits(self, config: Any, field: Field, option: Option) -> bool: ...

    def current(self, config: Any) -> dict[str, Any]: ...

    def validate(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> list[str]: ...

    def save(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> None: ...


def wizard_steps(plug: SetupPlug, config: Any, facts: PlugFacts) -> list[Step]:
    """De stappen van de wizard voor deze stekker, in vaste volgorde.

    Fail-closed: een onbekende, dubbele of wizard-eigen stap van de stekker, of een
    ontbrekende verplichte stap, geeft ``SetupPlugError`` in plaats van een halve wizard.
    """
    plug_steps = plug.steps(config, facts)
    by_kind: dict[str, Step] = {}
    for step in plug_steps:
        if step.kind not in ALL_STEP_KINDS:
            raise SetupPlugError(f"Onbekende stapsoort '{step.kind}'")
        if step.kind in WIZARD_OWN_STEPS:
            raise SetupPlugError(f"Stap '{step.kind}' is van de wizard, niet van de stekker")
        if step.kind in by_kind:
            raise SetupPlugError(f"Stap '{step.kind}' staat er dubbel in")
        by_kind[step.kind] = step
    missing = [kind for kind in REQUIRED_PLUG_STEPS if kind not in by_kind]
    if missing:
        raise SetupPlugError(f"Verplichte stappen ontbreken: {', '.join(missing)}")
    by_kind[STEP_PACKAGE] = Step(kind=STEP_PACKAGE)
    by_kind[STEP_REVIEW] = Step(kind=STEP_REVIEW)
    return [by_kind[kind] for kind in ALL_STEP_KINDS if kind in by_kind]
