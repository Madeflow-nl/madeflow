"""Ruimte per tafel (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_15, besloten 4)."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import Table
from kassa.services.tafelplan import save_floor_plan, table_state


def _tafel(naam: str, **extra: Any) -> dict[str, Any]:
    return {"naam": naam, "pos_x": 200, "pos_y": 200, "shape": "rond", "seats": 2, **extra}


@override_settings(ALLOWED_HOSTS=["*"])
class TafelRuimteTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        baas = User.objects.create_user(username="baas_r", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=baas, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.baas = Client()
        self.baas.login(username="baas_r", password="pw")  # noqa: S106

    def _plan(self, tafels: list[dict[str, Any]]) -> Any:
        return self.baas.post(
            "/api/tables/plan/",
            data=json.dumps({"tafels": tafels}),
            content_type="application/json",
            HTTP_HOST=self.host,
        )

    def test_ruimte_opslaan_en_teruglezen(self) -> None:
        resp = self._plan([_tafel("24", ruimte="Tuin terras"), _tafel("1")])
        self.assertEqual(resp.status_code, 200, resp.content)
        lijst = self.baas.get("/api/tables/", HTTP_HOST=self.host).json()["tafels"]
        self.assertEqual({t["naam"]: t["ruimte"] for t in lijst}, {"24": "Tuin terras", "1": ""})

    def test_ruimte_bijwerken_bij_opnieuw_opslaan(self) -> None:
        [tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=[_tafel("3")])
        self._plan([_tafel("3", id=tafel.pk, ruimte="Salon")])
        tafel.refresh_from_db()
        self.assertEqual(table_state(tafel)["ruimte"], "Salon")

    def test_te_lange_ruimte_geweigerd(self) -> None:
        resp = self._plan([_tafel("5", ruimte="x" * 41)])
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Table.objects.for_tenant(self.tenant).filter(naam="5").exists())

    def test_tafel_van_andere_zaak_blijft_ongemoeid(self) -> None:
        [vreemd] = save_floor_plan(
            tenant=self.other_tenant, actor=self.user, tafels=[_tafel("9", ruimte="Binnen")]
        )
        self._plan([_tafel("9", id=vreemd.pk, ruimte="Gekaapt")])
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.ruimte, "Binnen")
        self.assertEqual(Table.objects.for_tenant(self.tenant).get(naam="9").ruimte, "Gekaapt")
