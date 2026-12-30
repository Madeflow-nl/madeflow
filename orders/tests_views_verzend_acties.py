"""Verzendacties vanuit de orderlijst: JSON per rij, PDF printen, rechten en tenant."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import Order


class VerzendActieViewTests(TwoTenantTestCase):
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
            "total": Decimal("10"),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_ingepakt_geeft_verse_stap_per_rij(self) -> None:
        order = self._order()
        with patch("orders.services._order_ingepakt_email.enqueue"):
            resp = self.client.post(
                reverse("orders:verzend_actie"),
                {"actie": "ingepakt", "orders": [order.pk]},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        data = resp.json()
        self.assertTrue(data["success"])
        rij = data["rijen"][str(order.pk)]
        self.assertEqual(rij["reden"], "")
        # Zonder koppeling: na Ingepakt zelf Verzonden melden (geen adresstap, label maak je zelf).
        self.assertEqual(rij["verzend"]["stap"], "ingepakt")
        self.assertEqual(rij["verzend"]["acties"], ["verzonden", "printen"])
        self.assertFalse(rij["verzend"]["gekoppeld"])

    def test_weigering_staat_bij_de_rij(self) -> None:
        order = self._order(status="pending")
        data = self.client.post(
            reverse("orders:verzend_actie"),
            {"actie": "ingepakt", "orders": [order.pk]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        ).json()
        self.assertFalse(data["success"])
        self.assertIn("kan nu niet", data["rijen"][str(order.pk)]["reden"])

    def test_order_van_andere_bakkerij_is_een_formulierfout(self) -> None:
        vreemd = self._order(tenant=self.other_tenant)
        resp = self.client.post(
            reverse("orders:verzend_actie"),
            {"actie": "ingepakt", "orders": [vreemd.pk]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(Order.objects.get(pk=vreemd.pk).ingepakt_op)

    def test_onbekende_actie_is_een_formulierfout(self) -> None:
        order = self._order()
        resp = self.client.post(
            reverse("orders:verzend_actie"),
            {"actie": "wissen", "orders": [order.pk]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 400)

    def test_te_lage_rol_mag_niet(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )
        order = self._order()
        resp = self.client.post(
            reverse("orders:verzend_actie"),
            {"actie": "ingepakt", "orders": [order.pk]},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 403)

    def test_get_mag_niet(self) -> None:
        self.assertEqual(self.client.get(reverse("orders:verzend_actie")).status_code, 405)

    def test_printen_geeft_een_pdf_in_een_nieuw_tabblad(self) -> None:
        order = self._order()
        resp = self.client.post(
            reverse("orders:verzend_print"), {"actie": "printen", "orders": [order.pk]}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertEqual(resp["Cache-Control"], "no-store")

    def test_printen_van_andere_bakkerij_wordt_geweigerd(self) -> None:
        vreemd = self._order(tenant=self.other_tenant)
        resp = self.client.post(
            reverse("orders:verzend_print"), {"actie": "printen", "orders": [vreemd.pk]}
        )
        self.assertEqual(resp.status_code, 400)

    def test_adres_aanvullen_geeft_verse_stap(self) -> None:
        order = self._order(
            shipping_street="Dorpsstraat", shipping_postcode="1234AB", shipping_city="Ergens"
        )
        data = self.client.post(
            reverse("orders:verzend_adres"),
            {
                "order": order.pk,
                "straat": "Dorpsstraat",
                "huisnummer": "12",
                "postcode": "1234 ab",
                "plaats": "Ergens",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        ).json()
        self.assertTrue(data["success"])
        self.assertEqual(data["verzend"]["stap"], "betaald")
        self.assertEqual(data["verzend"]["adres"]["regel"], "Dorpsstraat 12")

    def test_adres_met_fout_geeft_melding(self) -> None:
        order = self._order()
        resp = self.client.post(
            reverse("orders:verzend_adres"),
            {"order": order.pk, "straat": "X", "huisnummer": "", "postcode": "1", "plaats": "Y"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("postcode", resp.json()["message"])


class VerzendStatusViewTests(TwoTenantTestCase):
    def _order(self, tenant: Any = None, **velden: Any) -> Order:
        tenant = tenant or self.tenant
        data: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer if tenant == self.tenant else self.other_customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10"),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_geeft_de_stap_van_eigen_post_bestellingen(self) -> None:
        eigen = self._order()
        vreemd = self._order(tenant=self.other_tenant)
        geen_post = self._order(shipping_method="")
        url = reverse("orders:verzend_status")
        rijen = self.client.get(url, {"ids": [eigen.pk, vreemd.pk, geen_post.pk]}).json()["rijen"]
        self.assertEqual(list(rijen), [str(eigen.pk)])
        self.assertEqual(rijen[str(eigen.pk)]["stap"], "betaald")

    def test_te_veel_of_ongeldige_ids_worden_geweigerd(self) -> None:
        url = reverse("orders:verzend_status")
        self.assertEqual(self.client.get(url, {"ids": list(range(1, 52))}).status_code, 400)
        self.assertEqual(self.client.get(url, {"ids": ["x"]}).status_code, 400)

    def test_post_mag_niet(self) -> None:
        self.assertEqual(self.client.post(reverse("orders:verzend_status")).status_code, 405)

    def test_aantal_queries_hangt_niet_af_van_het_aantal_rijen(self) -> None:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        url = reverse("orders:verzend_status")
        een = [self._order().pk]
        self.client.get(url, {"ids": een})  # sessie en tenant warm
        with CaptureQueriesContext(connection) as weinig:
            self.client.get(url, {"ids": een})
        veel = [self._order().pk for _ in range(20)]
        with CaptureQueriesContext(connection) as meer:
            self.client.get(url, {"ids": veel})
        self.assertEqual(len(weinig), len(meer))


class VerzondenViewTests(TwoTenantTestCase):
    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10"),
            "ingepakt_op": timezone.now(),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_ajax_geeft_verse_stap_onderweg(self) -> None:
        order = self._order()
        with patch("orders.services.order_status.OrderStatusService._send_shipped_email"):
            data = self.client.post(
                reverse("orders:verzend_verzonden"),
                {"order": order.pk, "track_trace_code": "3s abc"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            ).json()
        self.assertTrue(data["success"])
        self.assertEqual(data["verzend"]["stap"], "onderweg")
        self.assertEqual(Order.objects.get(pk=order.pk).track_trace_code, "3SABC")

    def test_vanaf_detail_terug_naar_detail(self) -> None:
        order = self._order()
        detail = reverse("orders:detail", args=[order.pk])
        with patch("orders.services.order_status.OrderStatusService._send_shipped_email"):
            resp = self.client.post(
                reverse("orders:verzend_verzonden"), {"order": order.pk, "next": detail}
            )
        self.assertRedirects(resp, detail, fetch_redirect_response=False)

    def test_order_van_andere_bakkerij_is_een_formulierfout(self) -> None:
        vreemd = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("1"),
        )
        resp = self.client.post(
            reverse("orders:verzend_verzonden"),
            {"order": vreemd.pk},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.get(pk=vreemd.pk).status, "processing")


class AdresVanafDetailTests(TwoTenantTestCase):
    def test_gewone_post_gaat_terug_naar_de_detail(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("1"),
        )
        detail = reverse("orders:detail", args=[order.pk])
        resp = self.client.post(
            reverse("orders:verzend_adres"),
            {
                "order": order.pk,
                "straat": "Dorpsstraat",
                "huisnummer": "3",
                "postcode": "1234AB",
                "plaats": "Ergens",
                "next": detail,
            },
        )
        self.assertRedirects(resp, detail, fetch_redirect_response=False)
        self.assertEqual(Order.objects.get(pk=order.pk).shipping_house_number, "3")
