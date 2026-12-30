"""Opgeslagen meldingen renderen in de werktaal van de lezer (COMMIT_86).

Een melding met een geregistreerde `event_code` wordt bij het lezen opgebouwd uit vaste,
vertaalbare zinnen met benoemde placeholders en de opgeslagen `event_params`. Een melding
zonder code, of met een onbekende code, toont de opgeslagen `title`/`message` als
NL-historie: die tekst wordt nooit verzonnen vertaald. Producers sluiten later aan via
`AlertService.create(event_code=..., event_params=...)` in begrensde tekstbatches.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.utils import translation
from django.utils.functional import Promise

from alerts.models import Alert


@dataclass(frozen=True)
class AlertEvent:
    """Vaste titel en tekst (gettext_lazy) met de toegestane parameternamen."""

    title: str | Promise
    message: str | Promise
    params: frozenset[str]


#: Register van renderbare gebeurtenissen; elke nieuwe code komt in een eigen tekstbatch
#: met alle vier taalvarianten.
ALERT_EVENTS: dict[str, AlertEvent] = {}


@dataclass(frozen=True)
class RenderedAlert:
    title: str
    message: str
    language: str
    historical: bool


class AlertEventError(ValueError):
    """Gebeurtenis of parameters passen niet in het register; er wordt niets opgeslagen."""


def validate_event(event_code: str, event_params: Mapping[str, Any]) -> dict[str, str | int]:
    """Controleer code en parameters vóór opslag: alleen bekende namen, tekst of getal."""
    event = ALERT_EVENTS.get(event_code)
    if event is None:
        raise AlertEventError("unknown_event")
    if set(event_params) != set(event.params):
        raise AlertEventError("params_mismatch")
    schoon: dict[str, str | int] = {}
    for naam, waarde in event_params.items():
        if isinstance(waarde, bool) or not isinstance(waarde, str | int):
            raise AlertEventError("param_type")
        schoon[naam] = waarde
    return schoon


def render_alert(alert: Alert, language: str) -> RenderedAlert:
    """Titel en tekst in `language`, of de opgeslagen NL-historie; leest alleen."""
    event = ALERT_EVENTS.get(alert.event_code) if alert.event_code else None
    params = alert.event_params if isinstance(alert.event_params, dict) else {}
    if event is None or set(params) != set(event.params):
        return RenderedAlert(alert.title, alert.message, "nl", True)
    with translation.override(language):
        return RenderedAlert(
            str(event.title).format(**params),
            str(event.message).format(**params),
            language,
            False,
        )
