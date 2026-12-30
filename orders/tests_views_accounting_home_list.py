"""Tests: de lijst "Zonder boeking" onder Rapportage."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.views.accounting_home_rows import home_groups


class AccountingHomeListTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        self.url = reverse("orders:accounting_home_list")

    def _order(self, **extra: Any) -> Order:
        moment = timezone.now() - timedelta(days=5)
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": moment,
            "completed_at": moment,
            "total": Decimal("12.50"),
            "payment_method": "not_paid",
            "billing_name": "Klant Zonder Thuis",
        }
        return Order.objects.create(**(fields | extra))

    def test_lege_lijst_zegt_dat_alles_een_boeking_heeft(self) -> None:
        response = self.client.get(self.url)
        self.assertContains(response, "Alles heeft een boeking")

    def test_afgerond_zonder_afrekening_staat_erin_met_link_naar_de_keuze(self) -> None:
        order = self._order()
        response = self.client.get(self.url)
        self.assertContains(response, "Afgerond zonder afrekening")
        self.assertContains(response, "Klant Zonder Thuis")
        self.assertContains(response, f"/orders/{order.pk}/?afrekenen=1")

    def test_bestelling_van_vandaag_staat_er_nog_niet_in(self) -> None:
        self._order(completed_at=timezone.now())
        self.assertEqual(home_groups(self.tenant), [])

    def test_andere_bakkerij_blijft_buiten_beeld(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-lijst")
        self._order(tenant=andere, billing_name="Vreemde Klant")
        self.assertEqual(len(home_groups(andere)), 1)
        self.assertNotContains(self.client.get(self.url), "Vreemde Klant")

    def test_alleen_de_eigenaar_ziet_de_lijst(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_EMPLOYEE
        )
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
