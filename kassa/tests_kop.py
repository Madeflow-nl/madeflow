"""Kop van de kassa zoals de demo (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_03)."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.tests_korting_verkooppaden import _kassier


@override_settings(ALLOWED_HOSTS=["*"])
class KopTests(MadeFlowTestCase):
    kassa_host: str
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassa_kop")

    def _html(self) -> str:
        resp = self.kassa.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_toestelnaam_in_de_kop(self) -> None:
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            device_token_hash=hash_device_token("kop-token"),
            label="Balie 1",
        )
        self.kassa.cookies[DEVICE_TOKEN_COOKIE] = "kop-token"

        self.assertIn('<span class="k-plek">Balie 1</span>', self._html())

    def test_zonder_toestel_geen_plek(self) -> None:
        self.assertNotIn('class="k-plek"', self._html())

    def test_teller_bezette_tafels_bij_zaal(self) -> None:
        html = self._html()
        self.assertIn('class="k-modetab-teller"', html)
        verkoop = (Path(settings.BASE_DIR) / "templates/kassa/verkoop.html").read_text()
        self.assertIn("$store.kassaTafels.open = openTafels.length", verkoop)

    def test_kop_laadt_eigen_stijl(self) -> None:
        self.assertIn("css/kassa/kop.css", self._html())

    def test_handheld_weet_of_er_tafels_zijn(self) -> None:
        """Een handheld met tafels start in Zaal (COMMIT_20): de body draagt dat."""
        from kassa.services.tafelplan import save_floor_plan

        self.assertIn('data-heeft-tafels="0"', self._html())
        save_floor_plan(
            tenant=self.tenant,
            actor=self.cashier,
            tafels=[{"naam": "1", "pos_x": 100, "pos_y": 100, "shape": "rond", "seats": 2}],
        )
        html = self._html()
        self.assertIn('data-heeft-tafels="1"', html)
        self.assertIn('document.addEventListener("alpine:initialized"', html)
        self.assertIn("css/kassa/handheld.css", html)
