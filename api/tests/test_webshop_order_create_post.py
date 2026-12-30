"""Webshop-checkout bij post zonder klantdag: serializer en de hele keten via /api/orders/."""

from __future__ import annotations

from datetime import date, time
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory

from api.serializers.webshop_order import OrderCreateSerializer
from api.tests._base import OrderCreateEndpointTestBase
from core.test_base import FrozenTimeMixin
from orders.models import Order

DONDERDAG = date(2026, 5, 7)  # FrozenTimeMixin: woensdag 6 mei 12:00


class _PostBase(FrozenTimeMixin, OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.bezorgdag_kiezen = False
        self.tenant.verzenddagen = [1, 2, 3, 4, 5]
        self.tenant.save()

    def _post_data(self) -> dict[str, Any]:
        data = self._delivery_order_data()
        data.pop("delivery_date")
        return data

    def _serializer(self, data: dict[str, Any]) -> OrderCreateSerializer:
        request = RequestFactory().post("/api/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.session = SessionStore()
        request.user = AnonymousUser()
        return OrderCreateSerializer(data=data, context={"request": request})


class PostSerializerTests(_PostBase):
    def test_zonder_datum_geldig_als_klant_geen_dag_kiest(self) -> None:
        serializer = self._serializer(self._post_data())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_zonder_datum_fout_als_klant_dag_kiest(self) -> None:
        self.tenant.bezorgdag_kiezen = True
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        serializer = self._serializer(self._post_data())
        self.assertFalse(serializer.is_valid())
        self.assertEqual(serializer.errors["delivery_date"], ["Required for delivery orders."])

    def test_shipping_method_van_client_genegeerd(self) -> None:
        serializer = self._serializer({**self._post_data(), "shipping_method": "brievenbuspakje"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("shipping_method", serializer.validated_data)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class PostKetenTests(_PostBase):
    def test_post_zonder_datum_201_met_verzenddag(self, mock_turnstile: MagicMock) -> None:
        # 60 = bezorgen met dag (55) + prijscategorie in de serializer + gesloten dagen
        # + verzendsoort uit de orderregels (regels lezen, shipping_method opslaan,
        # terugval pakket -> bezorgen), COMMIT_13a.
        # 60 -> 62 op 14 okt 2026: recepten per mail: buitendeur en vangnet kijken of er een digitaal
        # product in zit (orders/services/digitaal.py, 1 query per laag).
        # +1 op 14 okt 2026 (COMMIT_07): bij verwerken kijkt de order of er recepten
        # per mail in zitten (orders/services/recept_mail.py, 1 query).
        # 63 -> 56 op 17 nov 2026: bezorgen betaalt online (betalen bij afhalen kan alleen bij
        # afhalen); de order wacht op betaling en gaat hier dus niet meteen in behandeling.
        with self.assertNumQueries(56):
            response = self.client.post("/api/orders/", self._post_data(), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.delivery_date, DONDERDAG)
        self.assertEqual(order.shipping_method, "pakket")

    def test_bezorgen_met_dag_geen_extra_queries(self, mock_turnstile: MagicMock) -> None:
        """Met een meegestuurde dag slaat de serializer de post-check over.

        5 okt 2026: 56; 55 sinds verzendproduct_voor de btw-categorie meelaadt (COMMIT_11).
        """
        self.tenant.bezorgdag_kiezen = True
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        data = {**self._post_data(), "delivery_date": "2026-05-08"}
        # 55 -> 57 op 14 okt 2026: recepten per mail: buitendeur en vangnet kijken of er een digitaal
        # product in zit (orders/services/digitaal.py, 1 query per laag).
        # +1 op 14 okt 2026 (COMMIT_07): bij verwerken kijkt de order of er recepten
        # per mail in zitten (orders/services/recept_mail.py, 1 query).
        # 58 -> 51 op 17 nov 2026: zelfde reden als hierboven (online betalen, geen
        # directe overgang naar in behandeling).
        with self.assertNumQueries(51):
            response = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.delivery_date, date(2026, 5, 8))
        self.assertEqual(order.shipping_method, "")

    def test_geen_verzenddag_400_geen_order(self, mock_turnstile: MagicMock) -> None:
        self.tenant.verzenddagen = []
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(verzenddagen=[])
        response = self.client.post("/api/orders/", self._post_data(), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("geen verzenddag beschikbaar", response.content.decode())
        self.assertFalse(Order.objects.exists())
