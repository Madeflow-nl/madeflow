"""?-knop met hulppaneel op backoffice-schermen (core/templatetags/hulp_tags.py, docs/features/hulppagina.md)."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.template import Context, Template
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation

from core.test_base import MadeFlowTestCase, vereist_app
from recipes.models import Recipe


@vereist_app("landing")
class HulpKnopTest(MadeFlowTestCase):
    """Stappen uit de kopie in de code (hier een tijdelijke map), video van madeflow.nl."""

    def setUp(self) -> None:
        super().setUp()
        self.vast = Path(tempfile.mkdtemp(prefix="hulp_knop_test_"))
        self.addCleanup(shutil.rmtree, self.vast, True)
        patch = mock.patch("landing.hulp.VASTGELEGD", self.vast)
        patch.start()
        self.addCleanup(patch.stop)

    def zet_film(self) -> None:
        from landing.tests_hulp import _hulpfilm

        (self.vast / "recepturen.json").write_text(json.dumps(_hulpfilm()), encoding="utf-8")

    def render(self, sleutel: str = "recept-detail") -> str:
        return Template('{% load hulp_tags %}{% hulp_knop sleutel "Titel" %}').render(
            Context({"sleutel": sleutel})
        )

    def test_knop_en_paneel_met_film(self) -> None:
        self.zet_film()
        html = self.render()
        self.assertIn('data-hulp-knop="recept-detail"', html)
        self.assertIn('data-hulp-stap="bekijken/rekenen-10x"', html)
        self.assertIn(
            'data-video="https://madeflow.nl/media/films/recepturen/recepturen-720.mp4"', html
        )
        self.assertIn('data-poster="https://madeflow.nl/media/films/recepturen/poster.jpg"', html)
        self.assertIn('data-start="14"', html)
        self.assertIn("https://madeflow.nl/hulp/", html)
        self.assertIn("js/hulp-paneel.js", html)
        self.assertNotIn("<iframe", html)

    def test_knop_verborgen_tot_de_film_bereikbaar_is(self) -> None:
        # hulp-paneel.js haalt hidden pas weg als de poster op madeflow.nl laadt.
        self.zet_film()
        html = self.render()
        knop = html[html.index("<button") : html.index("</button>")]
        self.assertIn("hidden", knop)
        self.assertRegex(html, r'<aside class="hulp-paneel"[^>]*\shidden>')

    def test_niets_in_een_andere_taal(self) -> None:
        # De film en zijn stappen zijn Nederlands.
        self.zet_film()
        with translation.override("en"):
            self.assertNotIn("hulp-knop", self.render())
        with translation.override("nl"):
            self.assertIn("hulp-knop", self.render())

    def test_niets_zonder_film(self) -> None:
        self.assertNotIn("hulp-knop", self.render())

    def test_niets_bij_onbekende_sleutel(self) -> None:
        self.zet_film()
        self.assertNotIn("hulp-knop", self.render("bestaat-niet"))

    def test_niets_zonder_de_app_landing(self) -> None:
        self.zet_film()
        with mock.patch("core.templatetags.hulp_tags.apps.is_installed", return_value=False):
            self.assertNotIn("hulp-knop", self.render())

    def test_receptscherm_toont_de_knop(self) -> None:
        self.zet_film()
        recept = Recipe.objects.create(tenant=self.tenant, name="Desembrood")
        resp = self.client.get(reverse("recipes:recipe_detail", args=[recept.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'data-hulp-knop="recept-detail"')
        self.assertContains(resp, "Een recept bekijken en aanpassen")

    def test_receptscherm_zonder_film_werkt_gewoon(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Desembrood")
        resp = self.client.get(reverse("recipes:recipe_detail", args=[recept.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "data-hulp-knop")


class HulpBronTest(SimpleTestCase):
    """Wat de browser moet toestaan en verbergen (bronbestanden, zoals core/tests_sentry_pii.py)."""

    ROOT = Path(__file__).resolve().parent.parent

    def test_csp_laat_video_van_madeflow_nl_toe(self) -> None:
        deploy = (self.ROOT / "bakery_backoffice" / "settings" / "deploy.py").read_text()
        self.assertIn("media-src 'self' https://madeflow.nl; ", deploy)
        self.assertNotIn("frame-src 'self'", deploy)

    def test_hidden_wint_van_de_display_regels(self) -> None:
        css = (self.ROOT / "static" / "css" / "components" / "_hulp_paneel.css").read_text()
        regel = css[: css.index("display: none !important;")]
        for kiezer in (".hulp-knop[hidden]", ".hulp-paneel[hidden]", ".hulp-paneel [hidden]"):
            self.assertIn(kiezer, regel)
