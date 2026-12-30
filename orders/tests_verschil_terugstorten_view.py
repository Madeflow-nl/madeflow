"""HTTP-laag voor "Verschil terugstorten" en de velden in het opslaan-antwoord."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine
from orders.tests_services_verschil_terugstorten import _mollie
from payments.models import Payment, Refund
from products.models import Product


class VerschilTerugstortenViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_local_refund_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("14.00"),
            payment_method="mollie",
            status="ready_pickup",
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Rozijnenbrood", sku="RZ1", vat_category=self.vat_laag
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("7.00"),
            total_price=Decimal("14.00"),
            total_tax=Decimal("1.16"),
            tax_rate=Decimal("0.0900"),
        )
        Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("14.00"), mollie_payment_id="tr_een"
        )
        self.url = reverse("orders:refund_difference", args=[self.order.id])

    def _verlaag(self) -> dict[str, object]:
        payload = {"updates": [{"line_id": self.line.id, "quantity": 1, "price": 7.00}]}
        response = self.client.post(
            reverse("orders:api_update_lines", args=[self.order.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        data: dict[str, object] = response.json()
        return data

    def test_opslaan_antwoord_meldt_te_veel_betaald(self) -> None:
        data = self._verlaag()
        self.assertEqual(data["terug_te_storten"], "7.00")
        self.assertIs(data["kan_via_mollie"], True)

    def test_verhogen_meldt_niets(self) -> None:
        payload = {"updates": [{"line_id": self.line.id, "quantity": 3, "price": 7.00}]}
        response = self.client.post(
            reverse("orders:api_update_lines", args=[self.order.id]),
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.json()["terug_te_storten"], "0.00")

    def test_terugstorten_met_juist_bedrag(self) -> None:
        self._verlaag()
        with patch("payments.refund_service.MollieClient", return_value=_mollie()):
            response = self.client.post(self.url, {"bedrag": "7.00"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["gestart"], "7.00")
        self.assertEqual(Refund.objects.get().amount, Decimal("7.00"))

    def test_afwijkend_bedrag_geeft_409_zonder_refund(self) -> None:
        self._verlaag()
        response = self.client.post(self.url, {"bedrag": "8.00"})
        self.assertEqual(response.status_code, 409)
        self.assertIn("veranderd", response.json()["error"])
        self.assertFalse(Refund.objects.exists())

    def test_ongeldig_bedrag_geeft_400(self) -> None:
        response = self.client.post(self.url, {"bedrag": "abc"})
        self.assertEqual(response.status_code, 400)

    def test_get_niet_toegestaan(self) -> None:
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_andere_tenant_krijgt_404(self) -> None:
        self._verlaag()
        response = self.other_client.post(self.url, {"bedrag": "7.00"})
        self.assertIn(response.status_code, (403, 404))
        self.assertFalse(Refund.objects.exists())


class VerschilOpOrderdetailTests(TwoTenantTestCase):
    """De betaalkaart en de JS-data tonen het te veel betaalde bedrag."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_local_refund_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("7.00"),
            payment_method="mollie",
            status="ready_pickup",
        )
        self.betaling = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("14.00"), mollie_payment_id="tr_een"
        )
        self.url = reverse("orders:detail", args=[self.order.id])

    def test_te_veel_betaald_via_mollie_toont_rij_knop_en_modal(self) -> None:
        response = self.client.get(self.url)
        self.assertContains(response, '"verschilBedrag": "7.00"')
        self.assertContains(response, '"verschilViaMollie": true')
        self.assertContains(response, "Verschil terugstorten")
        self.assertContains(
            response, "Deze klant heeft al betaald. Wil je het verschil terugstorten?"
        )
        self.assertContains(response, "js/order-detail-refund.js")

    def test_pin_betaling_geeft_geen_mollie_route(self) -> None:
        self.betaling.method = "pointofsale"
        self.betaling.save(update_fields=["method"])
        response = self.client.get(self.url)
        self.assertContains(response, '"verschilBedrag": "7.00"')
        self.assertContains(response, '"verschilViaMollie": false')

    def test_zonder_verschil_staat_het_bedrag_op_nul(self) -> None:
        self.order.total = Decimal("14.00")
        self.order.save(update_fields=["total"])
        response = self.client.get(self.url)
        self.assertContains(response, '"verschilBedrag": "0.00"')
