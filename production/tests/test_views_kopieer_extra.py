"""Kopieer extra's: de endpoints in production/views_qv.py.

Vandaag = wo 6 mei 2026 (FrozenTimeMixin).
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from django.contrib.auth.models import User

from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from production.models import StockProduction
from products.models import Product

GISTEREN = date(2026, 5, 5)
VANDAAG = date(2026, 5, 6)
MORGEN = date(2026, 5, 7)
URL = "/production/copy-stock/"


class CopyViewTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant)
        StockProduction.objects.create(
            tenant=self.tenant, product=self.desem, production_date=GISTEREN, quantity=8
        )

    def _post(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        resp = self.client.post(URL, data=json.dumps(body), content_type="application/json")
        return resp.status_code, resp.json() if resp.status_code != 403 else {}

    def test_voorbeeld_geeft_de_regels_en_schrijft_niets(self) -> None:
        status, data = self._post(
            {"source_date": "2026-05-05", "target_date": "2026-05-07", "voorbeeld": True}
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["voorbeeld"])
        self.assertEqual(data["nieuw"], 1)
        self.assertEqual(data["regels"][0]["naam"], "Desem")
        self.assertFalse(StockProduction.objects.filter(production_date=MORGEN).exists())

    def test_uitvoeren_kopieert(self) -> None:
        status, data = self._post({"source_date": "2026-05-05", "target_date": "2026-05-07"})
        self.assertEqual(status, 200)
        self.assertFalse(data["voorbeeld"])
        self.assertTrue(StockProduction.objects.filter(production_date=MORGEN).exists())

    def test_foutpad_geeft_een_leesbare_message(self) -> None:
        status, data = self._post({"source_date": "2026-05-06", "target_date": "2026-05-06"})
        self.assertEqual(status, 400)
        self.assertEqual(data["message"], "Kies een andere dag dan de dag zelf.")

    def test_ongeldige_datum_geeft_400_met_message(self) -> None:
        status, data = self._post({"source_date": "gisteren", "target_date": "2026-05-07"})
        self.assertEqual(status, 400)
        self.assertTrue(data["message"])

    def test_rol_onder_bakker_krijgt_403(self) -> None:
        medewerker = User.objects.create_user(username="medewerker", password="x")
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        self.client.force_login(medewerker)
        status, _data = self._post({"source_date": "2026-05-05", "target_date": "2026-05-07"})
        self.assertEqual(status, 403)
        self.assertFalse(StockProduction.objects.filter(production_date=MORGEN).exists())


class RecenteDagenTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_alleen_tot_en_met_vandaag(self) -> None:
        desem = Product.objects.create(name="Desem", tenant=self.tenant)
        for dag in (GISTEREN, VANDAAG, MORGEN):
            StockProduction.objects.create(
                tenant=self.tenant, product=desem, production_date=dag, quantity=1
            )
        data = self.client.get("/production/recent-stock-dates/").json()
        self.assertEqual([d["date"] for d in data["dates"]], ["2026-05-06", "2026-05-05"])
