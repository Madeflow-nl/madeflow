"""Kassa-API accepteert keuzes met aantal (PLAN_KEUZELIJSTEN COMMIT_15, ADR-0025)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from kassa.tests_korting_verkooppaden import _kassier
from orders.models import Order
from products.models import Keuzelijst, ProductKeuzelijst, ProductOption


@override_settings(ALLOWED_HOSTS=["*"])
class KassaKeuzesTests(MadeFlowTestCase):
    kassa_host: str

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassakeuze")
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken A")
        self.pistache = ProductOption.objects.create(
            lijst=self.smaken, name="Pistache", price_adjustment=Decimal("0.50")
        )
        self.mango = ProductOption.objects.create(lijst=self.smaken, name="Mango")
        ProductKeuzelijst.objects.create(
            tenant=self.tenant,
            product=self.product,  # type: ignore[attr-defined]
            lijst=self.smaken,
            min=2,
            max=2,
            herhaling_mag=True,
        )

    def _afrekenen(self, **regel: Any) -> Any:
        body = {
            "lines": [{"product_id": self.product.pk, "quantity": 1, **regel}],  # type: ignore[attr-defined]
            "method": "pin",
            "idempotency_key": str(uuid4()),
        }
        return self.kassa.post(
            "/api/checkout/",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_keuzes_met_aantal_op_de_regel(self) -> None:
        resp = self._afrekenen(keuzes=[{"keuze_id": self.pistache.pk, "aantal": 2}])
        self.assertEqual(resp.status_code, 200, resp.content)
        line = Order.objects.get(pk=resp.json()["order_id"]).lines.get()
        self.assertEqual(
            [(o["name"], o["aantal"]) for o in line.selected_options], [("Pistache", 2)]
        )

    def test_te_weinig_smaken_geweigerd_met_tekst(self) -> None:
        resp = self._afrekenen(keuzes=[{"keuze_id": self.mango.pk, "aantal": 1}])
        self.assertEqual(resp.status_code, 400)
        self.assertIn("minstens 2", resp.content.decode())

    def test_aantal_nul_geweigerd_door_de_serializer(self) -> None:
        resp = self._afrekenen(keuzes=[{"keuze_id": self.mango.pk, "aantal": 0}])
        self.assertEqual(resp.status_code, 400)

    def test_vrij_bedrag_met_keuzes_geweigerd(self) -> None:
        body = {
            "lines": [
                {
                    "free_amount": "2.00",
                    "vat_category_id": self.vat_laag.pk,
                    "keuzes": [{"keuze_id": self.mango.pk}],
                }
            ],
            "method": "pin",
            "idempotency_key": str(uuid4()),
        }
        resp = self.kassa.post(
            "/api/checkout/",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 400)

    def test_oude_invoer_blijft_werken_zonder_regels(self) -> None:
        resp = self._afrekenen(selected_option_ids=[self.pistache.pk])
        self.assertEqual(resp.status_code, 200, resp.content)


class KeuzeSerializerTests(MadeFlowTestCase):
    def test_aantal_standaard_een_en_grenzen(self) -> None:
        from kassa.serializers import _KeuzeSerializer

        ok = _KeuzeSerializer(data={"keuze_id": 3})
        self.assertTrue(ok.is_valid(), ok.errors)
        self.assertEqual(ok.validated_data["aantal"], 1)
        for fout in ({"keuze_id": 0}, {"keuze_id": 3, "aantal": 0}, {"keuze_id": 3, "aantal": 100}):
            with self.subTest(fout=fout):
                self.assertFalse(_KeuzeSerializer(data=fout).is_valid())


class TableLineKeuzesSerializerTests(MadeFlowTestCase):
    def test_vorm(self) -> None:
        from kassa.serializers import TableLineKeuzesSerializer

        ok = TableLineKeuzesSerializer(
            data={
                "table_id": 1,
                "line_id": 2,
                "keuzes": [{"keuze_id": 3}],
                "idempotency_key": str(uuid4()),
            }
        )
        self.assertTrue(ok.is_valid(), ok.errors)
        self.assertFalse(TableLineKeuzesSerializer(data={"table_id": 1, "line_id": 2}).is_valid())
