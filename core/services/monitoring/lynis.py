"""Lynis-uitkomst voor de dagelijkse digest: hardening-index plus alle waarschuwingen.

Lynis draait op de host (lynis.timer, 23:30) en mag in de container niet bij zijn
root-rapport. ``scripts/host/lynis_samenvatting.py`` zet na elke run een klein
JSON-bestand in ``/var/lib/madeflow-lynis/`` (root, alleen-lezen in de cron gemount op
``/app/lynis``); dit leest dat bestand.

Zelfde houding als ``disk_usage``: een vaste regel in de digest, en een meting die
ontbreekt, verouderd of onleesbaar is telt als alarm ("niet gemeten"), nooit als groen.

Elke waarschuwing staat er elke nacht met haar ID bij, zodat niets stil uit beeld
verdwijnt (bv. "herstart nodig" na een kernel-update). Alleen NIEUWE waarschuwingen
(ten opzichte van de vorige run) kleuren de regel rood; bekende staan er grijs onder, zodat
een bewust geaccepteerd vals alarm (PKGS-7388 op prod) niet elke nacht alarmeert.

Alleen actief met ``LYNIS_MONITOR_ENABLED=1`` (servers waar de host-installatie draait);
anders geen regel, in plaats van een eeuwige "niet gemeten" op een installatie zonder Lynis.

Leaf-module: geen imports uit de digest zelf.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone

from core.logging import get_logger

logger = get_logger(__name__)

STATE_OK = "ok"
STATE_NIEUW = "nieuw"  # er is sinds de vorige run een waarschuwing bijgekomen
STATE_ONMEETBAAR = "onmeetbaar"  # bestand ontbreekt, te oud of onleesbaar

ALERT_STATES = frozenset({STATE_NIEUW, STATE_ONMEETBAAR})

# Ouder dan dit = de run van vannacht (23:30) is niet gelopen. De digest draait om 00:05,
# dus een verse run is een half uur oud; een gemiste nacht ruim 24 uur. Ruim onder 24 uur
# blijven, anders telt één gemiste nacht nog als vers (Persistent=false haalt hem niet in).
MAX_LEEFTIJD = timedelta(hours=12)
_MAX_BYTES = 1_000_000

_PAD = getattr(settings, "LYNIS_SAMENVATTING_PAD", "/app/lynis/lynis.json")


@dataclass
class LynisWaarschuwing:
    id: str
    tekst: str
    nieuw: bool


@dataclass
class LynisStatus:
    """Uitkomst van de laatste Lynis-run, klaar voor de digest-template."""

    state: str
    index: int | None = None
    waarschuwingen: list[LynisWaarschuwing] = field(default_factory=list)
    detail: str = ""

    @property
    def is_alert(self) -> bool:
        return self.state in ALERT_STATES

    @property
    def nieuwe(self) -> list[LynisWaarschuwing]:
        return [w for w in self.waarschuwingen if w.nieuw]


def lynis_voor_digest() -> LynisStatus | None:
    """De Lynis-regel voor de digest, of None als de bewaking op deze server uit staat."""
    if os.environ.get("LYNIS_MONITOR_ENABLED") != "1":
        return None
    return check_lynis()


def _lijst(data: dict[str, Any], sleutel: str) -> list[dict[str, str]]:
    waarde = data.get(sleutel, [])
    if not isinstance(waarde, list) or not all(
        isinstance(w, dict) and isinstance(w.get("id"), str) for w in waarde
    ):
        raise ValueError(f"{sleutel} heeft een onverwacht formaat")
    return waarde


def _lees(pad: str, nu: datetime) -> LynisStatus:
    with open(pad, encoding="utf-8") as f:
        data = json.loads(f.read(_MAX_BYTES))
    if not isinstance(data, dict):
        raise ValueError("samenvatting is geen object")
    gemeten_op = datetime.fromisoformat(data["gemeten_op"])
    if gemeten_op.tzinfo is None:
        raise ValueError("gemeten_op zonder tijdzone")
    index = int(data["index"])
    huidige = _lijst(data, "waarschuwingen")
    vorige_ids = {w["id"] for w in _lijst(data, "vorige_waarschuwingen")}

    if nu - gemeten_op > MAX_LEEFTIJD:
        uren = int((nu - gemeten_op).total_seconds() // 3600)
        return LynisStatus(
            STATE_ONMEETBAAR,
            index=index,
            detail=f"laatste run {uren} uur geleden; de nachtelijke run loopt niet",
        )

    waarschuwingen = [
        LynisWaarschuwing(w["id"], str(w.get("tekst", "")), w["id"] not in vorige_ids)
        for w in huidige
    ]
    nieuw = sum(1 for w in waarschuwingen if w.nieuw)
    if nieuw:
        return LynisStatus(
            STATE_NIEUW,
            index=index,
            waarschuwingen=waarschuwingen,
            detail=f"index {index}, {nieuw} nieuwe van {len(waarschuwingen)} waarschuwing(en)",
        )
    return LynisStatus(
        STATE_OK,
        index=index,
        waarschuwingen=waarschuwingen,
        detail=f"index {index}, {len(waarschuwingen)} bekende waarschuwing(en), niets nieuws",
    )


def check_lynis(pad: str | None = None, nu: datetime | None = None) -> LynisStatus:
    """Lees de samenvatting en bepaal de staat. Gooit nooit: elke fout wordt ONMEETBAAR."""
    try:
        return _lees(pad or _PAD, nu or timezone.now())
    except FileNotFoundError:
        return LynisStatus(STATE_ONMEETBAAR, detail="nog geen samenvatting van de nachtelijke run")
    except Exception as exc:  # noqa: BLE001 - de digest mag hier nooit op stuklopen
        logger.warning("lynis_samenvatting_onleesbaar", extra={"error": str(exc)})
        return LynisStatus(STATE_ONMEETBAAR, detail=f"samenvatting onleesbaar ({exc})")
