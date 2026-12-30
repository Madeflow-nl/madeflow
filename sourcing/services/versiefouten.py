"""Een receptversie die de massabalans of de trace niet kon doorrekenen, als melding op het scherm.

``reken_met_versies`` rekent dan met het huidige recept (zoals de nacht die versie ook gepland
laat). Tot 9 dec 2026 stond dat alleen in het serverlog; zo'n dag kan in een SKAL-overzicht dus
een ander recept tellen dan er die dag gold (koude blik dff5e9997, laag 5). Een view verzamelt de
versies met ``verzamel_versiefouten`` en toont ze; buiten zo'n blok blijft het bij de log.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from core.logging import get_logger

if TYPE_CHECKING:
    from recipes.models_versie import RecipeVersion

logger = get_logger(__name__)

_fouten: ContextVar[list[str] | None] = ContextVar("massabalans_versiefouten", default=None)


@contextmanager
def verzamel_versiefouten() -> Iterator[list[str]]:
    """Verzamel binnen dit blok de versies die niet door te rekenen waren ("Brood v3")."""
    lijst: list[str] = []
    token = _fouten.set(lijst)
    try:
        yield lijst
    finally:
        _fouten.reset(token)


def meld_versiefout(versies: list[RecipeVersion]) -> None:
    """``bij_fout`` voor ``reken_met_versies``: loggen en, binnen een verzamelblok, onthouden."""
    namen = [f"{v.recipe.name} v{v.nummer}" for v in versies]
    logger.warning("massabalans_versie_niet_doorgerekend", versies=namen)
    lijst = _fouten.get()
    if lijst is not None:
        lijst.extend(n for n in namen if n not in lijst)


def versiefout_tekst(versies: list[str]) -> str:
    """De waarschuwing voor SKAL-archief, PDF en CSV, gelijk aan die op de pagina (koude blik
    9453906d4, laag 7: het archief en de export misten hem). Leeg zonder versiefouten."""
    if not versies:
        return ""
    return (
        "Niet met de receptversie van die dag gerekend. Deze versies waren niet door te rekenen: "
        f"{', '.join(versies)}. Op die dagen telt het huidige recept. Kijk de versie na voor je "
        "deze periode afsluit."
    )
