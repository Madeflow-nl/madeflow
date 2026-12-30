"""Leestools van de brede agent-sleutel (ADR-0019). Lezen wijzigt niets en staat in het oproeplog.

Een domein registreert per tool een ``Lezer``: ``lees(tenant, params)`` geeft een dict zonder
telefoonnummers, mailadressen of geheimen. Klanttekst gaat apart onder ``klanttekst`` en zet de
klanttekst-rem aan (de view doet dat als ``bevat_klanttekst`` waar is).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.models import Tenant


@dataclass(frozen=True)
class Lezer:
    domein: str
    lees: Callable[[Tenant, dict[str, Any]], dict[str, Any]]
    bevat_klanttekst: bool = False


LEZERS: dict[str, Lezer] = {}


class LeesFout(Exception):
    def __init__(self, melding: str, status: int = 400) -> None:
        super().__init__(melding)
        self.status = status


def registreer(tool: str, lezer: Lezer) -> None:
    LEZERS[tool] = lezer


def lees(tenant: Tenant, tool: str, params: dict[str, Any]) -> tuple[Lezer, dict[str, Any]]:
    lezer = LEZERS.get(tool)
    if lezer is None:
        raise LeesFout("Onbekende leestool.", 404)
    return lezer, lezer.lees(tenant, params)
