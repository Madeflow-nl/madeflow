"""Waar staat de bakker in de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W7).

Leest het concept en de koppeling en zegt welke stappen er zijn, welke af zijn en welke de
eerste open stap is. Geen request en geen gebruiker: de boekhouderpagina (W9) leest hetzelfde.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.utils import timezone

from orders.models import AccountantInvite, AccountingConfig, AccountingSetupDraft
from orders.services.accounting_disconnect import has_live_keys
from orders.services.exact_connect import pending_division_choices
from orders.services.setup_wizard.contract import (
    ALL_STEP_KINDS,
    ROUTE_ACCOUNTANT,
    ROUTE_SELF,
    STEP_ACCOUNTANT,
    STEP_ADMINISTRATION,
    STEP_CONNECT,
    STEP_MONEY,
    STEP_PACKAGE,
    STEP_REVIEW,
    Option,
    Step,
    wizard_steps,
)
from orders.services.setup_wizard.draft import current_answers, get_draft, plug_facts
from orders.services.setup_wizard.registry import packages, plug_for

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class WizardState:
    package: str
    # De echte koppeling als die bij het pakket hoort, anders een lege die niet bewaard wordt.
    config: AccountingConfig | None
    connected: bool
    # Gekoppeld met een ander pakket: eerst ontkoppelen, de wizard koppelt er niet overheen.
    other_package: str
    # Er is een koppeling met dit pakket, maar die is nog niet af (administratie, activatie).
    unfinished: bool
    # De stappen die de eigenaar nu doorloopt; hangt af van de route.
    steps: list[Step]
    answers: dict[str, str] = field(default_factory=dict)
    # Ingelogd bij het pakket, maar de administratie is nog niet gekozen.
    pending_divisions: list[dict[str, str]] = field(default_factory=list)
    route: str = ROUTE_SELF
    # Elke vraag van het pakket, ook wat in deze route de boekhouder invult.
    all_steps: list[Step] = field(default_factory=list)
    # Er loopt een code: de boekhouder is aan zet.
    waiting: bool = False

    def is_done(self, step: Step) -> bool:
        if step.kind == STEP_PACKAGE:
            return bool(self.package)
        if step.kind == STEP_REVIEW or not self.connected:
            return False
        if step.kind == STEP_ACCOUNTANT:
            return not self.waiting and all(
                self.answers.get(f.key) for s in self.all_steps for f in s.fields if f.required
            )
        return all(self.answers.get(f.key) for f in step.fields if f.required)

    @property
    def first_open(self) -> int:
        """Nummer (vanaf 1) van de eerste stap die nog niet af is."""
        return next(
            (n for n, step in enumerate(self.steps, 1) if not self.is_done(step)), len(self.steps)
        )

    def number_of(self, kind: str) -> int:
        return next((n for n, step in enumerate(self.steps, 1) if step.kind == kind), 0)


# In de route van de boekhouder koppelt de eigenaar en kijkt hij na; de rest vult de boekhouder in.
_OWNER_STEPS = (STEP_PACKAGE, STEP_CONNECT, STEP_ADMINISTRATION, STEP_REVIEW)


def _route_steps(steps: list[Step], route: str) -> list[Step]:
    if route != ROUTE_ACCOUNTANT:
        return steps
    own = [step for step in steps if step.kind in _OWNER_STEPS]
    return [*own[:-1], Step(STEP_ACCOUNTANT), own[-1]]


def _waiting(tenant: Tenant) -> bool:
    return bool(
        AccountantInvite.objects.for_tenant(tenant)
        .filter(used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now())
        .exists()
    )


def _is_unfinished(stored: AccountingConfig | None, package: str) -> bool:
    """Halve koppeling met dit pakket. Na gewoon ontkoppelen staat er niets meer half."""
    if stored is None or stored.is_active:
        return False
    stored_package = stored.provider
    return stored_package == package and has_live_keys(stored)


def _route_of(draft: AccountingSetupDraft | None) -> str:
    return (draft.route if draft else "") or ROUTE_SELF


def wizard_state(tenant: Tenant) -> WizardState:
    draft = get_draft(tenant)
    stored = AccountingConfig.objects.for_tenant(tenant).first()
    active_package = stored.provider if stored is not None and stored.is_active else ""
    package = draft.package if draft else ""
    if not package and active_package in packages():
        package = active_package
    if not package:
        every = [Step(kind) for kind in ALL_STEP_KINDS]
        return WizardState("", None, False, "", False, every, all_steps=every)
    connected = bool(active_package) and active_package == package
    config = (
        stored
        if connected
        else AccountingConfig(tenant=tenant, provider=package, credentials={}, is_active=False)
    )
    plug = plug_for(package)
    answers = current_answers(plug, config) if connected else {}
    answers.update(draft.answers if draft else {})
    route = _route_of(draft)
    every = wizard_steps(plug, config, plug_facts(tenant))
    return WizardState(
        package=package,
        config=config,
        connected=connected,
        other_package=active_package if not connected else "",
        unfinished=_is_unfinished(stored, package),
        steps=_route_steps(every, route),
        all_steps=every,
        route=route,
        waiting=route == ROUTE_ACCOUNTANT and _waiting(tenant),
        answers=answers,
        pending_divisions=(
            pending_division_choices(stored) if _is_unfinished(stored, package) else []
        ),
    )


@dataclass(frozen=True)
class ReviewLine:
    label: str
    value: str
    missing: bool


@dataclass(frozen=True)
class ReviewStep:
    number: int
    kind: str
    lines: tuple[ReviewLine, ...]


def review(state: WizardState) -> list[ReviewStep]:
    """Elke vraag met de gekozen optie in leesbare vorm, per stap; voor de controlestap."""
    if not state.connected:
        return []
    plug = plug_for(state.package)
    steps: list[ReviewStep] = []
    for number, step in enumerate(state.all_steps, 1):
        if not step.fields:
            continue
        lines = []
        for f in step.fields:
            chosen = state.answers.get(f.key, "")
            names = {o.id: _readable(o) for o in plug.options(state.config, f)} if chosen else {}
            # Leeg en optioneel: zeg wat leeg betekent ("Leeg: ..."), geen kaal streepje.
            empty = "Leeg:" + f.help.split("Leeg:", 1)[1] if "Leeg:" in f.help else ""
            value = names.get(chosen, chosen) or empty
            lines.append(ReviewLine(f.label, value, f.required and not chosen))
        steps.append(ReviewStep(number, step.kind, tuple(lines)))
    return steps


def _readable(option: Option) -> str:
    """Rekening met nummer ervoor; waar het nummer ook de sleutel is (maand) alleen de naam."""
    if option.code and option.code != option.id:
        return f"{option.code} {option.name}".strip()
    return option.name or option.id


def shared_accounts(state: WizardState) -> list[str]:
    """Uitbetalers die dezelfde tussenrekening delen (Remco, 1 dec 2026): dan lukt afletteren
    per uitbetaling niet. Een waarschuwing, geen blokkade: bestaande inrichtingen blijven werken."""
    step = next((s for s in state.all_steps if s.kind == STEP_MONEY), None)
    if step is None:
        return []
    by_account: dict[str, list[str]] = {}
    for f in step.fields:
        chosen = state.answers.get(f.key, "")
        # Uitbetalers zijn de verplichte vragen; kassalades, afdracht naar de bank en
        # kasverschillen zijn optioneel en geen uitbetaler (proef testserver 2 dec).
        if chosen and f.required:
            by_account.setdefault(f"{f.kind}:{chosen}", []).append(f.label)
    return [
        f"{' en '.join(labels)} gebruiken dezelfde rekening. Dan kun je niet per uitbetaling "
        "afletteren; kies voor elke uitbetaler een eigen tussenrekening."
        for labels in by_account.values()
        if len(labels) > 1
    ]
