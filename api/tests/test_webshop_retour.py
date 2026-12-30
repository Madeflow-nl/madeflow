"""POST /api/orders/<token>/retour/ (COMMIT_25a)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, Retour
from orders.tests_retour_helpers import maak_heen_zending
from products.models import Product


@override_settings(RATELIMIT_ENABLE=False)
class RetourEndpointBasis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("16"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="ready_shipping",
        )
        self.token = self.order.set_tracking_token()
        self.order.save()
        maak_heen_zending(self.tenant, self.order)
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("8"),
            total_price=Decimal("16"),
        )
        self.api = APIClient()

    def _post(self, data: dict[str, Any], token: str | None = None) -> Any:
        return self.api.post(f"/api/orders/{token or self.token}/retour/", data, format="json")


class RetourEndpointTests(RetourEndpointBasis):
    def test_201(self) -> None:
        response = self._post(
            {"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}], "reden": "Te veel"}
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["status"], "aangemeld")
        self.assertEqual(Retour.objects.for_tenant(self.tenant).count(), 1)

    def test_400_bij_rommel(self) -> None:
        for data in (
            {"regels": [], "reden": "x"},
            {"regels": [{"orderregel_id": self.regel.pk, "aantal": 0}], "reden": "x"},
            {"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}] * 2, "reden": "x"},
        ):
            with self.subTest(data=data):
                self.assertEqual(self._post(data).status_code, 400)

    def test_reden_mag_leeg(self) -> None:
        response = self._post({"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}]})
        self.assertEqual(response.status_code, 201, response.content)

    def test_400_met_zin_uit_service(self) -> None:
        response = self._post({"regels": [{"orderregel_id": 999999, "aantal": 1}], "reden": "x"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("hoort niet bij deze bestelling", response.json()["error"])

    def test_404_onbekend_token(self) -> None:
        response = self._post(
            {"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}], "reden": "x"},
            token="11111111-2222-3333-4444-555555555555",
        )
        self.assertEqual(response.status_code, 404)

    @override_settings(RATELIMIT_ENABLE=True)
    def test_ratelimit(self) -> None:
        from django.core.cache import cache

        cache.clear()
        codes = [
            self._post(
                {"regels": [{"orderregel_id": 999999, "aantal": 1}], "reden": "x"}
            ).status_code
            for _ in range(6)
        ]
        self.assertEqual(codes[:5], [400] * 5)
        self.assertEqual(codes[5], 403)


@override_settings(RATELIMIT_ENABLE=False)
class RetourBetalenEndpointTests(RetourEndpointBasis):
    def _retour(self) -> Retour:
        self._post({"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}], "reden": "x"})
        retour: Retour = Retour.objects.for_tenant(self.tenant).get()
        return retour

    def test_betaal_url(self) -> None:
        from unittest.mock import patch

        retour = self._retour()
        with patch(
            "orders.services.retour_label.create_order_payment_link",
            return_value="https://mollie.test/pl",
        ):
            response = self.api.post(
                f"/api/orders/{self.token}/retour/{retour.pk}/betalen/", {}, format="json"
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"betaal_url": "https://mollie.test/pl"})

    def test_andere_order_of_onbekend_404(self) -> None:
        retour = self._retour()
        ander = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("1"),
        )
        token = ander.set_tracking_token()
        ander.save()
        for url in (
            f"/api/orders/{token}/retour/{retour.pk}/betalen/",
            f"/api/orders/{self.token}/retour/999999/betalen/",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.api.post(url, {}, format="json").status_code, 404)

    def test_gratis_400(self) -> None:
        retour = self._retour()
        Retour.objects.filter(pk=retour.pk).update(gratis=True)
        response = self.api.post(
            f"/api/orders/{self.token}/retour/{retour.pk}/betalen/", {}, format="json"
        )
        self.assertEqual(response.status_code, 400)
