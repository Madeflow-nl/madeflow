"""Exact Online koppelen: in welke administratie boekt MadeFlow.

``current/Me.CurrentDivision`` is de administratie waarin de gebruiker toevallig het laatst
werkte. Bij een boekhouder met tientallen administraties is dat geen keuze. Daarom: één
administratie wordt vanzelf gekozen, bij meer kiest de eigenaar en is de koppeling tot dan
niet actief. Een andere administratie kiezen wist de inrichting (andere rekeningen).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.exceptions import AccountingSyncError
from core.services.activity_log import log_activity
from orders.services.accounting_delivery_state import administration_locked, last_place
from orders.services.accounting_reconnect_gap import mark_gap
from orders.services.accounting_scope import restore_books_from
from orders.services.providers.exact_client import get_rows

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from orders.models import AccountingConfig

# Alles wat aan één administratie hangt en bij een andere administratie niet meer klopt.
_SETUP_KEYS = (
    "ledger_accounts",
    "ledger_accounts_mapping",
    "exact_setup",
    "exact_journals",
    "exact_vat_codes",
    # Rechten gelden per administratie (users/UserHasRights hangt onder de division).
    "setup_rights",
)


def _divisions(config: AccountingConfig) -> list[dict[str, str]]:
    return list((config.credentials or {}).get("divisions") or [])


def pending_division_choices(config: AccountingConfig | None) -> list[dict[str, str]]:
    """De keuzelijst zolang er nog gekozen moet worden; anders leeg."""
    if config is None or config.is_active:
        return []
    if (config.credentials or {}).get("division"):
        return []
    return _divisions(config)


def begin_connection(
    config: AccountingConfig,
    current_division: str,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> bool:
    """Haal de administraties op. True = dezelfde als voorheen en weer gekozen; False = kies zelf.

    Ook bij één administratie kiest de eigenaar (keuze 3 dec 2026): een login die toevallig alleen
    bij een andere zaak kan, zette MadeFlow anders stil in de verkeerde boekhouding. Alleen wie
    opnieuw koppelt met de administratie die al vastlag hoeft niets te kiezen.
    """
    # audit: geen gebruikersactie - onderdeel van het koppelen; de keuze zelf wordt gelogd
    if not current_division:
        raise AccountingSyncError("Exact Online gaf geen administratie terug")
    creds: dict[str, Any] = config.credentials or {}
    before = str(creds.get("division_bound") or creds.get("division") or "")
    creds["division"] = current_division  # alleen om het adres van de lijst te bouwen
    config.credentials = creds
    rows = get_rows(config, "system/Divisions?$select=Code,Description,CustomerName")
    divisions = [
        {
            "code": str(row.get("Code") or ""),
            "name": str(row.get("Description") or row.get("CustomerName") or ""),
        }
        for row in rows
        if row.get("Code")
    ]
    if not divisions:
        raise AccountingSyncError("Exact Online gaf geen administraties terug")
    creds["divisions"] = sorted(divisions, key=lambda d: d["name"].lower())
    # Al eerder geboekt: _bind neemt dezelfde en weigert een andere, met uitleg.
    known = before == divisions[0]["code"] or last_place(config.tenant_id, config.provider)
    if len(divisions) == 1 and known:
        try:
            _bind(config, divisions[0], actor=actor, request=request)
        except AccountingSyncError:
            # Geweigerd: geen spoor van de administratie waar de gebruiker toevallig in werkte.
            creds["division"] = ""
            raise
        return True
    creds["division"] = ""
    config.is_active = False
    return False


def choose_division(
    config: AccountingConfig,
    code: str,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
    choices: list[dict[str, str]] | None = None,
) -> None:
    """Leg de gekozen administratie vast. Alleen een administratie uit de opgehaalde lijst.

    ``choices``: de lijst die niet in de koppeling staat (boekhouder, V6d); anders die van de koppeling.
    """
    listed = _divisions(config) if choices is None else choices
    chosen = next((d for d in listed if d["code"] == str(code)), None)
    if chosen is None:
        raise AccountingSyncError("Onbekende administratie")
    _bind(config, chosen, actor=actor, request=request)
    config.save(
        update_fields=["credentials", "is_active", "last_error", "books_from", "updated_at"]
    )
    log_activity(
        tenant=config.tenant,
        actor=actor,
        action="accounting_division_chosen",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label="Exact Online",
        changes={"division": chosen["code"]},
        request=request,
    )


def force_division(config: AccountingConfig, code: str, *, name: str) -> None:
    """Beheer: bind toch aan een andere administratie, ook als er al pogingen zijn.

    Voor als bij het koppelen de verkeerde is gekozen. De inrichting wordt gewist (andere
    rekeningen); de ingangsdatum van de lijst blijft en de startdatum volgt die. Wat al naar de
    oude administratie ging staat daarna in de nachtelijke melding tot beheer het verklaart.
    """
    name = name.strip()
    if not name:
        raise AccountingSyncError("Geef de naam van wie dit doet.")
    chosen = next((d for d in _divisions(config) if d["code"] == str(code)), None)
    if chosen is None:
        raise AccountingSyncError("Onbekende administratie; koppel opnieuw zodat de lijst klopt.")
    _bind(config, chosen, force=True)
    restore_books_from(config)
    config.save(
        update_fields=["credentials", "is_active", "last_error", "books_from", "updated_at"]
    )
    log_activity(
        tenant=config.tenant,
        actor=None,
        action="accounting_division_forced",
        target_type="AccountingConfig",
        target_id=config.pk,
        target_label="Exact Online",
        changes={"division": chosen["code"], "by": name},
    )


def _bind(
    config: AccountingConfig,
    division: dict[str, str],
    *,
    force: bool = False,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Bind de koppeling aan deze administratie. ``force``: alleen het beheercommando.

    Zodra er een verzendpoging bestaat wordt een andere administratie geweigerd (ADR-0021
    regel 4): wat al is aangekomen zou in de nieuwe ontbreken zonder dat iets het meldt.
    """
    creds: dict[str, Any] = config.credentials or {}
    previous = creds.get("division_bound")
    if not force:
        locked = administration_locked(
            config.tenant_id, config.provider, division["code"], str(previous or "")
        )
        if locked:
            raise AccountingSyncError(locked)
    if previous and previous != division["code"]:
        for key in _SETUP_KEYS:
            creds.pop(key, None)
        config.books_from = None
    else:
        # Opnieuw koppelen na ontkoppelen: de startdatum was gewist, de ingangsdatum niet.
        was_off = config.books_from is None
        restore_books_from(config)
        if was_off and config.books_from is not None:
            # De dagen van toen het ontkoppeld was wachten op de bakker (COMMIT_6k, keuze 4a).
            mark_gap(config, creds, actor=actor, request=request)
    creds["division"] = division["code"]
    creds["division_bound"] = division["code"]
    creds["division_name"] = division["name"]
    config.credentials = creds
    config.is_active = True
    config.last_error = ""
