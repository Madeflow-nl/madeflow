"""Voorstellen en 'past niet' voor de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W5).

Gedeeld door alle stekkers, zonder pakketnamen: een stekker geeft per veld een ``Rule`` (welke
rekeningnummers en woorden passen, welke soorten bij de vraag horen). Nooit gokken: alleen
een voorstel bij precies één kandidaat. 'Past niet' is een waarschuwing, geen blokkade; het
opslaan blijft aan de regels van het pakket.
"""

from __future__ import annotations

from dataclasses import dataclass

from orders.services.setup_wizard.contract import Option, Suggestion

# Een soort die de stekker niet kent (oude cache zonder soort): daar oordelen we niet over.
_UNKNOWN_KINDS = ("", "0")


@dataclass(frozen=True)
class Rule:
    """Wat bij een vraag past. ``kinds`` leeg: geen oordeel over de soort."""

    codes: tuple[str, ...] = ()
    # Soorten die het voorstel sturen (een vaste functie in het pakket), na het nummer.
    prefer_kinds: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    # Is er maar één keuze, dan is dat het voorstel (dagboeken, btw-codes).
    only_one: bool = False


def suggest(options: list[Option], rule: Rule) -> Suggestion | None:
    """Het voorstel voor een veld, of None bij nul of meer dan één kandidaat."""
    by_code = [o for o in options if o.code in rule.codes]
    if by_code:
        return _one(by_code, f"Rekening {by_code[0].code} uit het standaard rekeningschema")
    by_kind = [o for o in options if o.kind in rule.prefer_kinds]
    if by_kind:
        return _one(by_kind, f'"{by_kind[0].name}" is in je pakket de rekening voor deze vraag')
    words = tuple(w.lower() for w in rule.words)
    by_word = [o for o in options if any(w in o.name.lower() for w in words)]
    if by_word:
        return _one(by_word, f'"{by_word[0].name}" past bij deze vraag')
    if rule.only_one:
        return _one(options, "De enige keuze die past")
    return None


def fits_kind(option: Option, rule: Rule) -> bool:
    """Hoort de soort van deze optie bij de vraag? Onbekende soort: geen oordeel (past)."""
    return not rule.kinds or option.kind in _UNKNOWN_KINDS or option.kind in rule.kinds


def _one(candidates: list[Option], reason: str) -> Suggestion | None:
    if len(candidates) != 1:
        return None
    return Suggestion(option_id=candidates[0].id, reason=reason)
