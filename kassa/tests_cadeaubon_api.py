"""HTTP-oppervlak van de cadeaubon aan de kassa: wie mag, wat weigert, en per bakkerij gescheiden."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.services.balierekening import open_balierekening
from orders.models import Order
from payments.models import Payment
from vouchers.tests_hulp import maak_bon, maak_product, zet_bonnen_aan

CODE = "7K2M-9XQP-4HTD"


@override_settings(ALLOWED_HOSTS=["*"])
class CadeaubonApiTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        zet_bonnen_aan(self.tenant)
        coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        maak_bon(self.tenant, CODE, "25.00")
        self.tafel = open_balierekening(
            tenant=self.tenant,
            actor=self.user,
            lines=[{"product_id": coupe.pk, "quantity": 2}],
            idempotency_key=uuid4(),
        )
        self.order = Order.objects.get(pk=self.tafel.current_order_id or 0)
        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")

    def _post(self, path: str, body: dict[str, Any], *, client: Client | None = None) -> Any:
        return (client or self.client).post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    def test_saldo_opvragen(self) -> None:
        resp = self._post("/api/cadeaubon/saldo/", {"code": "7k2m 9xqp 4htd"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json(),
            {
                "saldo": "25.00",
                "bon": "4HTD",
                "geldig_tot": None,
                "tarief": None,
                "max_bedrag": None,
            },
        )

    def test_ijsbon_geeft_tarief_en_maximum_op_de_rekening(self) -> None:
        maak_bon(self.tenant, "AAAA-BBBB-CCCC", "500.00", vat_rate=Decimal("0.0900"))
        with patch("vouchers.services.single_purpose.BOOKING_READY", True):
            resp = self._post(
                "/api/cadeaubon/saldo/", {"code": "AAAA-BBBB-CCCC", "table_id": self.tafel.pk}
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["tarief"], "9%")
        self.assertEqual(Decimal(resp.json()["max_bedrag"]), self.order.outstanding_balance)

    def test_saldo_van_een_onbekende_code_geeft_een_zin(self) -> None:
        resp = self._post("/api/cadeaubon/saldo/", {"code": "R3WN-6GJC-8VYA"})
        self.assertEqual(resp.status_code, 409)
        self.assertIn("kennen we niet", resp.json()["detail"])

    def test_saldo_zonder_code_of_met_kapotte_json_is_een_400(self) -> None:
        self.assertEqual(self._post("/api/cadeaubon/saldo/", {}).status_code, 400)
        resp = self.client.post(
            "/api/cadeaubon/saldo/",
            data="{",
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 400)

    def test_inwisselen_rondt_de_verkoop_af(self) -> None:
        resp = self._post("/api/cadeaubon/inwisselen/", {"table_id": self.tafel.pk, "code": CODE})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["klaar"])
        self.assertEqual(data["order_id"], self.order.pk)
        self.assertEqual(Order.objects.get(pk=self.order.pk).payment_method, "cadeaubon")

    def test_inwisselen_van_een_deel_laat_de_rest_open(self) -> None:
        resp = self._post(
            "/api/cadeaubon/inwisselen/",
            {"table_id": self.tafel.pk, "code": CODE, "amount": "10.00"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["openstaand"], str(self.order.total - Decimal("10.00")))
        self.assertEqual(resp.json()["bon_saldo"], "15.00")

    def test_meer_dan_er_openstaat_is_een_409_zonder_betaling(self) -> None:
        resp = self._post(
            "/api/cadeaubon/inwisselen/",
            {"table_id": self.tafel.pk, "code": CODE, "amount": "24.99"},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_niet_ingelogd_komt_er_niet_in(self) -> None:
        resp = self._post("/api/cadeaubon/saldo/", {"code": CODE}, client=Client())
        self.assertEqual(resp.status_code, 302)
        resp = self._post(
            "/api/cadeaubon/inwisselen/", {"table_id": self.tafel.pk, "code": CODE}, client=Client()
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_medewerker_van_een_andere_bakkerij_komt_er_niet_in(self) -> None:
        vreemd = User.objects.create_user(username="vreemd", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=vreemd, tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        client = Client()
        client.login(username="vreemd", password="pw")
        resp = self._post(
            "/api/cadeaubon/inwisselen/", {"table_id": self.tafel.pk, "code": CODE}, client=client
        )
        self.assertIn(resp.status_code, (302, 403, 404))
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_get_mag_niet(self) -> None:
        resp = self.client.get("/api/cadeaubon/saldo/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 405)

    def test_opnieuw_printen_weigert_zonder_login_en_bij_een_vreemde_bestelling(self) -> None:
        resp = self._post("/api/cadeaubon/printen/", {"order_id": self.order.pk}, client=Client())
        self.assertEqual(resp.status_code, 302)
        resp = self._post("/api/cadeaubon/printen/", {"order_id": 99999999})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(self._post("/api/cadeaubon/printen/", {}).status_code, 400)

    def test_opnieuw_printen_zonder_verkochte_bon_maakt_geen_opdracht(self) -> None:
        resp = self._post("/api/cadeaubon/printen/", {"order_id": self.order.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"opdrachten": 0, "meldingen": []})
