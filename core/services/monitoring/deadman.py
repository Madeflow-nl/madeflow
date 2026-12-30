"""Gedeeld resultaattype voor de dode-man-checks (bewaking die zichzelf bewaakt).

Een stilletjes kapot bewakingssysteem is gevaarlijker dan geen. ``check_sentry_alive``
(in ``sentry.py``) en ``check_posthog_alive`` (in ``posthog.py``) geven elk een
``DeadmanCheck`` terug; de digest toont ze in een "Bewaking"-sectie. Dit is een leaf-
module zonder import van de checks zelf (voorkomt een circulaire import).
"""

from __future__ import annotations

from dataclasses import dataclass

STATE_OK = "ok"  # bron leeft (recent event / API bereikbaar)
STATE_SILENT = "stil"  # 24u geen events = pipeline kapot (alleen zinvol voor PostHog)
STATE_FAILED = "faalde"  # API-fout/timeout terwijl een key gezet is = fail-closed melding
STATE_NOT_CONFIGURED = "uit"  # geen key gezet = neutrale regel, geen vals alarm

# States die in de digest aandacht vragen (rood). "uit" en "ok" niet.
ALERT_STATES = frozenset({STATE_SILENT, STATE_FAILED})


@dataclass
class DeadmanCheck:
    """Uitkomst van een dode-man-check voor één observability-bron."""

    source: str  # "Sentry" / "PostHog"
    state: str  # een van de STATE_*-constanten
    detail: str = ""  # korte mensregel, bv. "laatste event 3u geleden" of "HTTP 401"

    @property
    def is_alert(self) -> bool:
        """True als deze check aandacht vraagt (stil of gefaald)."""
        return self.state in ALERT_STATES
