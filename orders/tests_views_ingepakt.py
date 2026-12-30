"""Ingepakt melden via de backoffice: view, statusblok en quickview (verzendkoppeling.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.services.status_track import build_status_track


class IngepaktViewTests(TwoTenantTestCase):
    def _order(self, tenant: Any = None, **velden: Any) -> Order:
        tenant = tenant or self.tenant
        data: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer if tenant == self.tenant else self.other_customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "total": Decimal("10.00"),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_post_meldt_ingepakt_en_gaat_terug_naar_de_detail(self) -> None:
        order = self._order()
        detail = reverse("orders:detail", kwargs={"order_id": order.pk})
        resp = self.client.post(reverse("orders:ingepakt"), {"orders": [order.pk], "next": detail})
        self.assertRedirects(resp, detail, fetch_redirect_response=False)
        self.assertIsNotNone(Order.objects.get(pk=order.pk).ingepakt_op)

    def test_ajax_geeft_json(self) -> None:
        order = self._order()
        resp = self.client.post(
            reverse("orders:ingepakt"),
            {"orders": [order.pk]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(
            resp.json(), {"success": True, "message": "Gemeld als ingepakt.", "ingepakt": 1}
        )

    def test_externe_next_wordt_genegeerd(self) -> None:
        order = self._order()
        resp = self.client.post(
            reverse("orders:ingepakt"), {"orders": [order.pk], "next": "https://evil.example/"}
        )
        self.assertRedirects(resp, reverse("orders:list"), fetch_redirect_response=False)

    def test_order_van_andere_bakkerij_wordt_niet_geraakt(self) -> None:
        vreemd = self._order(tenant=self.other_tenant)
        resp = self.client.post(
            reverse("orders:ingepakt"),
            {"orders": [vreemd.pk]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(Order.objects.get(pk=vreemd.pk).ingepakt_op)

    def test_get_mag_niet(self) -> None:
        self.assertEqual(self.client.get(reverse("orders:ingepakt")).status_code, 405)

    def test_statusblok_laat_onderweg_bij_post_niet_aanklikken(self) -> None:
        track = build_status_track(self._order(), update_status_url="/x/")
        stap = track[2]
        self.assertEqual(stap["label"], "Onderweg")
        self.assertIsNone(stap["transition_action_url"])
        gewoon = build_status_track(self._order(shipping_method=""), update_status_url="/x/")
        self.assertEqual(gewoon[2]["transition_action_url"], "/x/")

    def test_quickview_toont_kaart_verzending_bij_post(self) -> None:
        order = self._order()
        resp = self.client.get(reverse("orders:order_quickview", kwargs={"pk": order.pk}))
        self.assertContains(resp, "Status · Pakket")
        self.assertContains(resp, "data-qv-ajax")
        self.assertNotContains(resp, 'data-new-status="ready_shipping"')
