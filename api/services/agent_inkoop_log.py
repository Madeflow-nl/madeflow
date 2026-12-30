"""Logboekregel voor elke inkoop-schrijfactie van de agent (ADR-0019 Regel 8 en Regel 6).

De inkoopsleutel schrijft direct, zonder ontgrendeling of voorstel. Elke schrijfactie, ook een
weigering op een grens, komt daarom in het beveiligde logboek, met levering- en regel-id's en
nooit bestandsinhoud. ``agent_logboek.schrijf`` weigert zelf geheimen, mailadressen en
telefoonnummers.
"""

from __future__ import annotations

from typing import Any

from api.models import AgentLogboek, AgentToken
from api.services import agent_logboek

DOMEIN = "inkoop"


def log_inkoop(
    token: AgentToken,
    tool: str,
    levering_id: int | None,
    voor: dict[str, Any] | None,
    na: dict[str, Any] | None,
    uitkomst: str,
    *,
    ip: str | None = None,
) -> AgentLogboek:
    """Schrijf één logboekregel in domein ``inkoop`` voor deze sleutel en levering."""
    return agent_logboek.schrijf(
        token.tenant,
        agent_logboek.Regel(
            tool=tool,
            domein=DOMEIN,
            uitkomst=uitkomst,
            sleutel_id=token.pk,
            sleutel_label=token.label,
            maker_id=token.uitgegeven_door_id,
            ip=ip,
            object_type="levering" if levering_id is not None else "",
            object_id=str(levering_id) if levering_id is not None else "",
            voor=voor,
            na=na,
        ),
    )
