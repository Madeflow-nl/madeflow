"""Helper: zet het structure_match "neem deeg over"-contract (`DoughTakeover`) om naar
de `raw_parse`-payload die de import-review opslaat en die confirm (COMMIT_4) leest om
een basisdeeg-wrapper te bouwen i.p.v. een dubbel deeg.

Gedeeld door de review-laag (opslaan, COMMIT_3) en straks confirm (lezen/bouwen,
COMMIT_4), zodat scherm en opslag niet driften en review.py niet verder groeit.

Pure functies: geen DB en geen schrijf - de review-laag bezit de `raw_parse`-mutatie.
Fail-closed (ADR-0002): zonder basisdeeg-target levert de helper niets, zodat er nooit
stil een verkeerde koppeling ontstaat.
"""

from __future__ import annotations

from typing import Any

from recipes.constants import ComponentRole
from recipes.services.recipe_create import ComponentInput
from recipes.services.recipe_import.match import normalize_name
from recipes.services.recipe_import.structure_match import DoughTakeover

# Sleutel in `raw_parse`: genormaliseerde recept-naam -> basisdeeg-payload. Name-keyed
# (net als `raw["links"]`), zodat confirm de payload op dezelfde naam-as kan opzoeken.
RAW_KEY = "basisdeeg"


def build_payload(takeover: DoughTakeover) -> dict[str, Any] | None:
    """Zet het C2-contract om naar de raw-payload.

    Vorm: `{"target": <bestaand recept-id>, "covered": [genormaliseerde sub-namen],
    "extras": [import-component-namen]}`. `target` = het bestaande deeg dat als
    basisdeeg dient; `covered` = de sublagen die dat basisdeeg al levert (confirm dropt
    ze, anti-dubbeltel); `extras` = de echte toevoegingen (de Soaker) die blijven.

    `None` als er geen basisdeeg-target is (geen containment) -> fail-closed, niets
    koppelen."""
    if takeover.basisdeeg_target is None:
        return None
    return {
        "target": takeover.basisdeeg_target,
        "covered": sorted(takeover.covered_subs),
        "extras": list(takeover.extras),
    }


def basisdeeg_component(payload: dict[str, Any], *, display_order: int = 0) -> ComponentInput:
    """De basisdeeg-koppeling als **rest-gewicht**: `percentage` én `amount_grams` op
    None, zodat de engine basis = totaal - de (verdringende) extra's rekent. `pct=100`
    zou FOUT zijn bij een verdringende extra (basis + soaker telt dan > totaal). Spiegelt
    exact de handmatige wizard-payload (io.js stuurt ook geen percentage)."""
    return ComponentInput(
        child_recipe_id=int(payload["target"]),
        role=ComponentRole.BASISDEEG,
        percentage=None,
        amount_grams=None,
        display_order=display_order,
    )


def is_covered(payload: dict[str, Any], child_name: str) -> bool:
    """Of een component-link al door het basisdeeg gedekt wordt (droppen, anti-dubbeltel).
    De gedekte sublagen (voordeeg/desem) komen via het basisdeeg mee; ze ook als eigen
    link houden zou ze dubbel tellen."""
    return normalize_name(child_name) in set(payload.get("covered", []))
