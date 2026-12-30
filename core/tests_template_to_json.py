"""``to_json`` mag een script-blok niet laten breken.

BakteamROOD okt 2026 (BTR-2026-0101): ``{{ line.selected_options|to_json|safe }}``
staat in een ``<script>`` in de orderdetail. Een optienaam met ``</script>`` brak
daar uit en draaide als script in het scherm van de eigenaar (stored XSS van
bakker naar eigenaar). ``to_json`` escapet nu ``<``, ``>`` en ``&`` als
JSON-unicode-escapes, net als Django's ``json_script``.
"""

from __future__ import annotations

import json
import re

from django.template import Context, Template
from django.test import SimpleTestCase

from core.templatetags.core_tags import to_json

PAYLOAD = {"optie": "</script><script>alert(1)</script>", "en": "a & b"}


class ToJsonEscapeTests(SimpleTestCase):
    def test_geen_ruwe_script_tekens(self) -> None:
        out = to_json(PAYLOAD)
        self.assertNotIn("<", out)
        self.assertNotIn(">", out)
        self.assertNotIn("&", out)
        self.assertEqual(json.loads(out), PAYLOAD)

    def test_in_script_met_safe_breekt_niet_uit(self) -> None:
        html = Template(
            "{% load core_tags %}<script>var d = {{ v|to_json|safe }};</script>"
        ).render(Context({"v": PAYLOAD}))
        # Precies één script-tag open en dicht: de optienaam opent er geen tweede.
        self.assertEqual(len(re.findall(r"<script", html)), 1)
        self.assertEqual(len(re.findall(r"</script", html)), 1)

    def test_in_attribuut_blijft_geldige_json(self) -> None:
        html = Template('{% load core_tags %}<div data-x="{{ v|to_json }}"></div>').render(
            Context({"v": PAYLOAD})
        )
        waarde = re.search(r'data-x="([^"]*)"', html)
        assert waarde is not None
        import html as html_mod

        self.assertEqual(json.loads(html_mod.unescape(waarde.group(1))), PAYLOAD)
