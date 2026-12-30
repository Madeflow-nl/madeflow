"""De herinneringsdagen in de Facturatie-rij gaan als JSON door autoescape.

BakteamROOD okt 2026 (vault: bug-resterende-safe-json-plekken-na-fable5-audit):
``row.current_value|safe`` stond in een Alpine ``@click``-attribuut. Zonder
escaping kon een waarde met een aanhalingsteken het attribuut breken. Nu
``|to_json`` zonder ``|safe``: geldige JSON, en autoescape vangt de quotes.
"""

from __future__ import annotations

import html
import json
import re
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase


class FacturatieReminderDaysJsonTests(SimpleTestCase):
    def _render(self, waarde: object) -> str:
        row = SimpleNamespace(
            field_name="reminder_days",
            label="Herinneringsdagen",
            current_value=waarde,
            modal_help="",
            is_overridden=False,
            default_value=None,
        )
        return render_to_string(
            "customers/_partials/_facturatie.html",
            {"customer_account": SimpleNamespace(pk=1), "facturatie_rows": [row]},
        )

    def _click(self, out: str) -> str:
        match = re.search(r"@click=\"(\$store\.overrideModal\.show\('reminder_days'[^\"]*)\"", out)
        assert match is not None
        return html.unescape(match.group(1))

    def test_lijst_wordt_geldige_json(self) -> None:
        click = self._click(self._render([0, 3]))
        self.assertIn("[0, 3]", click)

    def test_aanhalingsteken_breekt_attribuut_niet(self) -> None:
        out = self._render(['x" onmouseover="alert(1)'])
        self.assertNotIn('onmouseover="alert(1)', out)
        click = self._click(out)
        json_deel = re.search(r"'Herinneringsdagen', (\[.*\]), ''", click)
        assert json_deel is not None
        self.assertEqual(json.loads(json_deel.group(1)), ['x" onmouseover="alert(1)'])
