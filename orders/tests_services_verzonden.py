"""Zonder koppeling zelf Verzonden melden: onderweg + onderweg-mail, alleen zonder koppeling."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling
from orders.models import Order
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from orders.services.verzonden import (
    VerzondenGeweigerd,
    bezorgd_weigerreden,
    markeer_bezorgd,
    markeer_verzonden,
    verzonden_weigerreden,
)

SHIPPED = "orders.services.order_status.OrderStatusService._send_shipped_email"


class VerzondenTests(TwoTenantTestCase):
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
            # Vooraf betaald: afronden vraagt dan geen afrekenkeuze.
            "payment_method": "mollie",
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_zet_onderweg_met_code_en_stuurt_onderweg_mail(self) -> None:
        order = self._order()
        with patch(SHIPPED) as mail:
            markeer_verzonden(
                tenant=self.tenant, order=order, actor=self.user, track_trace_code="3SABC"
            )
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_shipping")
        self.assertEqual(order.track_trace_code, "3SABC")
        mail.assert_called_once()
        self.assertTrue(
            ActivityLog.objects.filter(action="order_verzonden", target_id=order.pk).exists()
        )

    def test_met_koppeling_meldt_postnl_het_zelf(self) -> None:
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        order = self._order()
        with self.assertRaisesMessage(VerzondenGeweigerd, "PostNL dit zelf"):
            markeer_verzonden(tenant=self.tenant, order=order, actor=self.user)
        self.assertEqual(Order.objects.get(pk=order.pk).status, "processing")

    def test_geen_post_niet_open_of_andere_bakkerij(self) -> None:
        for order in (
            self._order(shipping_method=""),
            self._order(status="pending"),
            self._order(tenant=self.other_tenant),
        ):
            with self.subTest(order=order.pk):
                self.assertIsNotNone(verzonden_weigerreden(self.tenant, order))

    def test_grendel_handmatig_alleen_zonder_koppeling(self) -> None:
        order = self._order()
        with self.assertRaises(InvalidTransitionError):
            OrderStatusService().transition(order, "ready_shipping", via="backoffice")
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        with self.assertRaises(InvalidTransitionError):
            OrderStatusService().transition(order, "ready_shipping", via="handmatig")

    def test_ontkoppeld_met_mislukte_zending_mag_zelf_melden(self) -> None:
        from integrations.models import Zending

        koppeling = VervoerderKoppeling.objects.create(
            tenant=self.tenant, provider="nep", is_active=False
        )
        order = self._order()
        Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="r",
            status="fout",
        )
        self.assertIsNone(verzonden_weigerreden(self.tenant, order))
        Zending.objects.filter(order=order).update(status="onderweg")
        self.assertIn("al onderweg", verzonden_weigerreden(self.tenant, order) or "")

    def test_zonder_koppeling_zelf_bezorgd_melden(self) -> None:
        order = self._order(status="ready_shipping")
        markeer_bezorgd(tenant=self.tenant, order=order, actor=self.user)
        self.assertEqual(Order.objects.get(pk=order.pk).status, "completed")
        self.assertTrue(ActivityLog.objects.filter(action="order_bezorgd").exists())

    def test_bezorgd_melden_alleen_onderweg_en_zonder_koppeling(self) -> None:
        self.assertIn("nog niet onderweg", bezorgd_weigerreden(self.tenant, self._order()) or "")
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        order = self._order(status="ready_shipping")
        with self.assertRaisesMessage(VerzondenGeweigerd, "PostNL de bezorging zelf"):
            markeer_bezorgd(tenant=self.tenant, order=order, actor=self.user)
