"""Concept en bevestigen van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W6).

``save_answers`` bewaart keuzes per stap in het concept en raakt de koppeling niet.
``confirm_draft`` controleert alles opnieuw vlak voor het opslaan (tweede laag naast het Form
van de stap) en bewaart dan alles of niets: de inrichting via de stekker van het pakket en de
startdatum via ``set_books_from``. Daarna een regel in het activiteitenlog en weg met het concept.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.services.activity_log import log_activity
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.accounting_scope import set_books_from
from orders.services.accounting_setup_facts import setup_facts
from orders.services.setup_wizard.contract import (
    PlugFacts,
    RightsPlug,
    SetupPlug,
    wizard_steps,
)
from orders.services.setup_wizard.registry import plug_for

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

START_DATE_KEY = "books_from"


class DraftNotFound(Exception):
    """Deze bakkerij heeft geen concept (of het is van een andere bakkerij)."""


class DraftRefused(Exception):
    """Bevestigen geweigerd; ``errors`` zegt waarom. Er is niets opgeslagen."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ".join(errors))
        self.errors = errors


def get_draft(tenant: Tenant) -> AccountingSetupDraft | None:
    draft: AccountingSetupDraft | None = AccountingSetupDraft.objects.for_tenant(tenant).first()
    return draft


def plug_facts(tenant: Tenant) -> PlugFacts:
    """Wat de stekker over deze bakkerij moet weten; bitcoin zoals het huidige scherm."""
    return PlugFacts(setup=setup_facts(tenant), bitcoin=bool(tenant.bitcoin_enabled))


def save_answers(
    tenant: Tenant,
    package: str,
    answers: dict[str, Any],
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    route: str | None = None,
) -> AccountingSetupDraft:
    """Bewaar keuzes in het concept. Ander pakket: het concept begint leeg.

    ``route``: wie het invult; ``None`` laat de keuze staan. Wisselen houdt de antwoorden.
    """
    plug_for(package)  # onbekend pakket: fout, geen concept
    draft = get_draft(tenant) or AccountingSetupDraft(tenant=tenant, package=package)
    if draft.package != package:
        draft.package, draft.answers = package, {}
    draft.answers = {**draft.answers, **{str(k): str(v or "") for k, v in answers.items()}}
    if route is not None:
        draft.route = route
    draft.updated_by = actor if getattr(actor, "is_authenticated", False) else None  # type: ignore[assignment]
    draft.save()
    return draft


def current_answers(plug: SetupPlug, config: Any) -> dict[str, str]:
    """Wat al af is via de koppeling zelf: de inrichting die er staat en de startdatum."""
    answers = {str(k): str(v or "") for k, v in plug.current(config).items()}
    if config.books_from:
        answers[START_DATE_KEY] = config.books_from.isoformat()
    return answers


def missing_required(
    plug: SetupPlug, config: Any, facts: PlugFacts, answers: dict[str, Any]
) -> list[str]:
    """Verplichte vragen zonder antwoord, in de volgorde van de wizard."""
    return [
        f"Vul in: {field.label}."
        for step in wizard_steps(plug, config, facts)
        for field in step.fields
        if field.required and not str(answers.get(field.key) or "")
    ]


def confirm_draft(
    tenant: Tenant,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> None:
    """Sla het concept op via de stekker, alles of niets. Alleen de eigenaar roept dit aan."""
    draft = get_draft(tenant)
    if draft is None:
        raise DraftNotFound("Er is geen concept om te bevestigen.")
    config = AccountingConfig.objects.for_tenant(tenant).first()
    if config is None or draft.package != config.provider:
        raise DraftRefused(["Koppel eerst het pakket uit de wizard; daarna kun je opslaan."])
    if config.approval_pending:
        from orders.services.setup_wizard.approval import APPROVE_FIRST

        raise DraftRefused([APPROVE_FIRST])
    plug, facts = plug_for(draft.package), plug_facts(tenant)
    # Een stap die af is via de koppeling (administratie, startdatum) staat niet in het concept.
    answers = {**current_answers(plug, config), **draft.answers}
    books_from, date_errors = _start_date(answers)
    errors = [
        *missing_required(plug, config, facts, answers),
        *date_errors,
        *plug.validate(config, answers, facts),
        *_missing_rights(plug, config),
    ]
    if errors:
        raise DraftRefused(errors)
    with transaction.atomic():
        # Twee keer klikken: de tweede vindt geen concept meer en bewaart niets.
        locked = AccountingSetupDraft.objects.for_tenant(tenant).select_for_update()
        if not locked.filter(pk=draft.pk).exists():
            raise DraftNotFound("Deze inrichting is al opgeslagen.")
        plug.save(config, answers, facts)
        if books_from != config.books_from:
            set_books_from(config, books_from, actor=actor)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="settings_updated",
            target_type="accounting_config",
            target_id=config.pk,
            target_label=f"Boekhoudwizard: inrichting bevestigd ({draft.package})",
            request=request,
        )
        draft.delete()


def _missing_rights(plug: SetupPlug, config: AccountingConfig) -> list[str]:
    """Ontbrekende rechten uit de laatste controle houden het starten tegen (keuze 3 dec 2026).

    Alleen een echt "nee" van het pakket; niet te lezen houdt niets tegen, anders legt een
    storing bij het pakket het inrichten stil. Geen geldige bewaarde uitkomst (nooit
    gecontroleerd, of tegen een oudere rechtenlijst): eerst nu controleren (koude blik 7 dec 2026).
    """
    if not isinstance(plug, RightsPlug):
        return []
    report = plug.rights(config) or plug.check_rights(config)
    if not report.missing:
        return []
    return [
        f"Je kunt nog niet starten. In je boekhoudpakket ontbreekt: {', '.join(report.missing)}. "
        "Laat het aanzetten en klik bij Rechten op Opnieuw controleren."
    ]


def _start_date(answers: dict[str, Any]) -> tuple[date | None, list[str]]:
    value = str(answers.get(START_DATE_KEY) or "")
    if not value:
        return None, []
    try:
        return date.fromisoformat(value), []
    except ValueError:
        return None, ["Kies een geldige startdatum."]
