"""View-tests voor het voorraad-correctie-endpoint (Fase A3, voordeur).

De Form bindt de JSON-body; kale JSON zonder geldige velden of een cross-tenant
product mag de business-logica niet omzeilen (400).
"""

from __future__ import annotations

import json

from django.http import HttpResponse
from django.urls import reverse

from production.models import CorrectieRichting, StockCorrection
from production.tests.test_services_voorraad_correctie import VoorraadCorrectieBase


class VoorraadCorrectieViewTests(VoorraadCorrectieBase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("production:save_voorraad_correctie")

    def _post(self, payload: dict[str, object]) -> HttpResponse:
        return self.client.post(  # type: ignore[return-value]
            self.url, data=json.dumps(payload), content_type="application/json"
        )

    def test_post_boekt_correctie(self) -> None:
        self._stock(30)
        resp = self._post(
            {"product": self.product.id, "correction_date": "2026-06-20", "gecorrigeerde_stand": 25}
        )
        self.assertEqual(resp.status_code, 200)
        body = json.loads(resp.content)
        self.assertEqual(body["verschil"], -5)
        self.assertEqual(body["richting"], CorrectieRichting.DERVING)
        self.assertTrue(StockCorrection.objects.filter(product=self.product).exists())

    def test_kale_json_zonder_velden_is_400(self) -> None:
        resp = self._post({"onzin": 1})
        self.assertEqual(resp.status_code, 400)

    def test_cross_tenant_product_via_view_is_400(self) -> None:
        ander = self._voorraad_product("Makronen B", tenant=self.other_tenant)
        resp = self._post(
            {"product": ander.id, "correction_date": "2026-06-20", "gecorrigeerde_stand": 5}
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(StockCorrection.objects.filter(product=ander).exists())
