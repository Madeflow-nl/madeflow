"""Het MadeFlow-beeldmerk in de webshopfooter is optioneel.

In de open versie ontbreekt het logobestand (merkbeeld, exclude). De manifest-opslag geeft
dan een ValueError; zonder vangnet crashte elke webshoppagina (proefinstallatie 12 nov).
"""

from __future__ import annotations

from unittest import mock

from django.template import Context, Template
from django.test import SimpleTestCase

from shop.templatetags.footer_merken import MADEFLOW_LOGO_MARK, madeflow_logo_url

_SNIPPET = (
    "{% load footer_merken %}{% madeflow_logo_url as logo %}"
    '{% if logo %}<img src="{{ logo }}">{% endif %}MadeFlow'
)


class MadeflowLogoUrlTests(SimpleTestCase):
    def test_met_bestand_geeft_de_static_url(self) -> None:
        self.assertIn(MADEFLOW_LOGO_MARK, madeflow_logo_url())

    def test_zonder_manifestregel_leeg_en_geen_crash(self) -> None:
        with mock.patch(
            "django.contrib.staticfiles.storage.staticfiles_storage.url",
            side_effect=ValueError("Missing staticfiles manifest entry"),
        ):
            self.assertEqual(madeflow_logo_url(), "")
            html = Template(_SNIPPET).render(Context({}))
        self.assertEqual(html, "MadeFlow")

    def test_met_bestand_toont_de_footer_het_logo(self) -> None:
        html = Template(_SNIPPET).render(Context({}))
        self.assertIn("<img src=", html)
        self.assertIn(MADEFLOW_LOGO_MARK, html)
