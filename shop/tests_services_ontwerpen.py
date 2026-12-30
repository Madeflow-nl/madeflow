"""Tests voor de sjabloonkeuze: maatwerk, dan ontwerp, dan thema (shop/services/ontwerpen.py).

Vast ligt: maatwerk van bakkerij A komt nooit bij B; een slug met vreemde tekens doet niet mee;
zonder maatwerk en zonder ontwerpmap geldt het thema.
"""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from django.test import override_settings

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from shop.services.ontwerpen import heeft_eigen_homepage, kandidaten, kies_sjabloon


def _met_maatwerk(map_: Path) -> list[dict[str, Any]]:
    templates: list[dict[str, Any]] = copy.deepcopy(settings.TEMPLATES)
    templates[0]["DIRS"] = [*templates[0]["DIRS"], map_]
    return templates


class OntwerpenTest(MadeFlowTestCase):
    def test_zoekvolgorde_maatwerk_ontwerp_thema(self) -> None:
        self.tenant.slug = "brood-depot"

        self.assertEqual(
            kandidaten(self.tenant, "atelier", "homepage.html"),
            [
                "maatwerk/brood-depot/homepage.html",
                "webshop/ontwerpen/atelier/homepage.html",
                "webshop/thema/homepage.html",
            ],
        )

    def test_vreemde_slug_of_ontwerp_doet_niet_mee(self) -> None:
        self.tenant.slug = "../geheim"

        self.assertEqual(
            kandidaten(self.tenant, "../x", "homepage.html"), ["webshop/thema/homepage.html"]
        )

    def test_atelier_en_klassiek_zonder_maatwerk(self) -> None:
        self.assertEqual(
            kies_sjabloon(self.tenant, "atelier", "homepage.html"),
            "webshop/ontwerpen/atelier/homepage.html",
        )
        self.assertEqual(
            kies_sjabloon(self.tenant, "klassiek", "homepage.html"), "webshop/thema/homepage.html"
        )

    def test_maatwerk_van_a_komt_nooit_bij_b(self) -> None:
        a = Tenant.objects.create(name="A", slug="bakkerij-a")
        b = Tenant.objects.create(name="B", slug="bakkerij-b")
        with tempfile.TemporaryDirectory() as tmp:
            pad = Path(tmp) / "maatwerk" / "bakkerij-a"
            pad.mkdir(parents=True)
            (pad / "homepage.html").write_text("maatwerk A")
            with override_settings(TEMPLATES=_met_maatwerk(Path(tmp))):
                self.assertEqual(
                    kies_sjabloon(a, "atelier", "homepage.html"),
                    "maatwerk/bakkerij-a/homepage.html",
                )
                self.assertEqual(
                    kies_sjabloon(b, "atelier", "homepage.html"),
                    "webshop/ontwerpen/atelier/homepage.html",
                )


class HeeftEigenHomepageTest(MadeFlowTestCase):
    def test_alleen_met_het_thema(self) -> None:
        self.tenant.website_theme_enabled = False

        self.assertFalse(heeft_eigen_homepage(self.tenant, "atelier"))

    def test_ontwerp_wel_klassiek_niet(self) -> None:
        self.tenant.website_theme_enabled = True

        self.assertTrue(heeft_eigen_homepage(self.tenant, "atelier"))
        self.assertFalse(heeft_eigen_homepage(self.tenant, "klassiek"))

    def test_maatwerk_telt(self) -> None:
        self.tenant.website_theme_enabled = True
        with tempfile.TemporaryDirectory() as tmp:
            pad = Path(tmp) / "maatwerk" / self.tenant.slug
            pad.mkdir(parents=True)
            (pad / "homepage.html").write_text("eigen")
            with override_settings(TEMPLATES=_met_maatwerk(Path(tmp))):
                self.assertTrue(heeft_eigen_homepage(self.tenant, "klassiek"))
