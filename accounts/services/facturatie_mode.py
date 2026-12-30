"""Facturatie-stand: één bron voor de per-klant facturatie-keuze (lezen).

De klantkaart en de 3-standen-modal leunen op dezelfde drie standen, afgeleid
uit twee bestaande velden (geen nieuw model-veld):

- ``HAND``    -> invoice_frequency="manual", auto_send_invoice=False
- ``CONCEPT`` -> invoice_frequency in {weekly, biweekly, monthly}, auto_send_invoice=False
- ``AUTO``    -> auto_send_invoice=True (de frequentie stuurt nog steeds het *maken*)

Pure functies zonder DB-query: alle velden komen al geladen mee. ``derive_mode``
en ``mode_to_fields`` zijn elkaars inverse; ``auto_send_blocker`` is de enige
bron voor "mag stand Automatisch aan?" en wordt gedeeld door de service-guard
(COMMIT_2) en de UI-greyout (COMMIT_4), zodat de regel niet op twee plekken kan
driften.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from accounts.services.overridable import (
    INVOICE_FREQUENCY_CHOICES_LIST,
    _validate_invoice_frequency,
    _validate_invoice_start_date,
)


class FacturatieMode(StrEnum):
    """De drie standen waarin een klant gefactureerd kan worden."""

    HAND = "hand"
    CONCEPT = "concept"
    AUTO = "auto"


_FREQ_LABELS = dict(INVOICE_FREQUENCY_CHOICES_LIST)


def derive_mode(invoice_frequency: str, auto_send_invoice: bool) -> FacturatieMode:
    """Leid de facturatie-stand af uit de twee bestaande velden.

    ``auto_send_invoice`` True -> AUTO, ook bij freq="manual" (rand-staat: de
    stand is Automatisch, de combi-form dwingt later een frequentie af). Anders
    "manual" -> HAND, anders CONCEPT.
    """
    if auto_send_invoice:
        return FacturatieMode.AUTO
    if invoice_frequency == "manual":
        return FacturatieMode.HAND
    return FacturatieMode.CONCEPT


def mode_to_fields(mode: FacturatieMode, frequency: str) -> tuple[str, bool]:
    """Inverse van :func:`derive_mode`: (invoice_frequency, auto_send_invoice).

    HAND -> ("manual", False); CONCEPT -> (frequency, False); AUTO ->
    (frequency, True). De caller (COMMIT_2) levert een geldige niet-manual
    ``frequency`` aan voor CONCEPT/AUTO.
    """
    if mode == FacturatieMode.HAND:
        return "manual", False
    if mode == FacturatieMode.CONCEPT:
        return frequency, False
    return frequency, True  # AUTO


def auto_send_blocker(allows_on_account: bool, has_email: bool) -> str | None:
    """Reden waarom stand 'Automatisch versturen' niet kan, of None als het mag.

    Enige bron voor deze invariant (gedeeld met
    ``account_settings._check_business_rules`` vanaf COMMIT_2): automatisch
    mailen veronderstelt dat de klant op rekening kan kopen EN een e-mailadres
    heeft.
    """
    if not allows_on_account:
        return gettext("Factuur automatisch versturen vereist dat 'Op rekening kopen' aan staat.")
    if not has_email:
        return gettext("Factuur automatisch versturen vereist een e-mailadres op de klant.")
    return None


def validate_facturatie_state(
    *,
    mode: FacturatieMode,
    frequency: str,
    next_date: date | None,
    allows_on_account: bool,
    has_email: bool,
) -> None:
    """Fail-closed validatie van een voorgestelde facturatie-staat.

    Garandeert (geldt ook bij directe service-call, niet alleen aan de buitendeur):
    - HAND: geen eis aan frequentie of datum.
    - CONCEPT/AUTO: ``frequency`` is een geldige niet-"manual" keuze EN
      ``next_date`` is verplicht en niet in het verleden (Beslist 2).
    - AUTO: op-rekening + e-mailadres aanwezig (via :func:`auto_send_blocker`,
      Beslist 3) - vangnet achter de UI-greyout.

    Raise ``ValidationError`` bij overtreding; geeft None als de staat mag.
    """
    if mode == FacturatieMode.HAND:
        return
    if not frequency or frequency == "manual":
        raise ValidationError(
            gettext("Kies een frequentie voor 'Concept klaarzetten' of 'Automatisch versturen'.")
        )
    _validate_invoice_frequency(frequency)  # onbekende code -> ValidationError
    _validate_invoice_start_date(next_date)  # leeg of in verleden -> ValidationError (Beslist 2)
    if mode == FacturatieMode.AUTO:
        blocker = auto_send_blocker(allows_on_account, has_email)
        if blocker is not None:
            raise ValidationError(blocker)


def _freq_label(frequency: str) -> str:
    """Leesbaar label voor een frequentie-code; valt fail-safe terug op de code."""
    label = _FREQ_LABELS.get(frequency)
    return str(label) if label else frequency


def _chip_text(
    voorvoegsel: str, frequency: str, next_invoice_date: date | None, *, bakkerij_uit: bool = False
) -> str:
    """Chiptekst als hele zin: '<stand>, <frequentie> op <datum>' of '... nog niet ingepland'."""
    waarden = {
        "frequentie": _freq_label(frequency).lower(),
        "datum": next_invoice_date.strftime("%d-%m-%Y") if next_invoice_date else "",
    }
    gepland = next_invoice_date is not None
    if voorvoegsel == "automatisch":
        tekst = (
            gettext("automatisch, %(frequentie)s op %(datum)s")
            if gepland
            else gettext("automatisch, %(frequentie)s nog niet ingepland")
        )
    elif bakkerij_uit:
        tekst = (
            gettext("concept, %(frequentie)s op %(datum)s (automatisch staat bakkerij-breed uit)")
            if gepland
            else gettext(
                "concept, %(frequentie)s nog niet ingepland (automatisch staat bakkerij-breed uit)"
            )
        )
    else:
        tekst = (
            gettext("concept, %(frequentie)s op %(datum)s")
            if gepland
            else gettext("concept, %(frequentie)s nog niet ingepland")
        )
    return tekst % waarden


def build_facturatie_chip(
    *,
    mode: FacturatieMode,
    frequency: str,
    next_invoice_date: date | None,
    tenant_auto_send_on: bool,
) -> dict[str, str]:
    """Chip-samenvatting voor de klantkaart-rij 'Facturatie'.

    Geeft ``{"text", "tone"}`` met tone in {neutral, concept, auto}. Stand AUTO
    degradeert naar de concept-tint zolang de bakkerij-brede vlag uit staat: de
    chip belooft nooit 'automatisch' wat (door ``tenant_auto_send_on=False``)
    niet gebeurt.
    """
    if mode == FacturatieMode.HAND:
        return {"text": gettext("handmatig"), "tone": "neutral"}

    if mode == FacturatieMode.AUTO and tenant_auto_send_on:
        return {
            "text": _chip_text("automatisch", frequency, next_invoice_date),
            "tone": "auto",
        }
    if mode == FacturatieMode.AUTO:
        # Bakkerij-breed uit -> blijft feitelijk concept tot de tenant-vlag aan gaat.
        return {
            "text": _chip_text("concept", frequency, next_invoice_date, bakkerij_uit=True),
            "tone": "concept",
        }
    return {"text": _chip_text("concept", frequency, next_invoice_date), "tone": "concept"}
