"""manage.py klanten_live: telt alleen actieve, echte klanten met een livedatum."""

from __future__ import annotations

from datetime import date
from io import StringIO

from django.core.management import call_command

from core.management.commands.klanten_live import live_klanten
from core.models import Tenant
from core.test_base import MadeFlowTestCase


class KlantenLiveTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.update(live_sinds=None)

    def _uitvoer(self) -> list[str]:
        out = StringIO()
        call_command("klanten_live", stdout=out)
        return out.getvalue().split()

    def test_niemand_live_geeft_nul(self) -> None:
        self.assertEqual(self._uitvoer(), ["LIVE=0"])

    def test_live_klant_telt_met_slug(self) -> None:
        self.tenant.live_sinds = date(2027, 2, 1)
        self.tenant.save(update_fields=["live_sinds"])
        self.assertEqual(self._uitvoer(), ["LIVE=1", self.tenant.slug])

    def test_demo_en_uitgezette_tenant_tellen_niet(self) -> None:
        self.tenant.live_sinds = date(2027, 2, 1)
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["live_sinds", "is_demo"])
        self.assertEqual(live_klanten(), [])
        self.tenant.is_demo = False
        self.tenant.is_active = False
        self.tenant.save(update_fields=["is_demo", "is_active"])
        self.assertEqual(live_klanten(), [])
