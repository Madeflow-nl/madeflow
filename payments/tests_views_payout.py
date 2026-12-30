"""Tests voor het Uitbetalingen-scherm (`payments/views_payout.py`): verklaar-knop + weergave."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.models import ReconciliationAck, TenantStaff
from core.test_base import MadeFlowTestCase
from payments.models import MolliePayout

_URL = reverse("orders:payout_uitbetalingen")
_COUPLED = "payments.views_payout.is_mollie_connected"


class PayoutVerklaarViewTests(MadeFlowTestCase):
    def _onverklaard(self, *, sid: str = "stl_1", unexplained: str = "3.00") -> MolliePayout:
        return MolliePayout.objects.create(
            tenant=self.tenant,
            settlement_id=sid,
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("100.00"),
            reconciliation_status=MolliePayout.RECON_ONVERKLAARD,
            unexplained_amount=Decimal(unexplained),
        )

    def test_employee_gets_403(self) -> None:
        employee = User.objects.create_user(username="emp", password="x")
        TenantStaff.objects.create(
            user=employee, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        client = Client()
        client.force_login(employee)
        self.assertEqual(client.get(_URL).status_code, 403)

    def test_onverklaard_shows_knop(self) -> None:
        self._onverklaard(sid="stl_1")
        with patch(_COUPLED, return_value=True):
            resp = self.client.get(_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Dit klopt")
        self.assertContains(resp, 'name="settlement_id"')

    def test_post_acknowledges_and_softens(self) -> None:
        self._onverklaard(sid="stl_1", unexplained="3.00")
        resp = self.client.post(_URL, {"settlement_id": "stl_1"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 1)

        with patch(_COUPLED, return_value=True):
            after = self.client.get(_URL)
        self.assertContains(after, "Verklaard")
        self.assertNotContains(after, 'name="settlement_id"')  # geen knop meer

    def test_post_non_onverklaard_no_ack(self) -> None:
        MolliePayout.objects.create(
            tenant=self.tenant,
            settlement_id="stl_2",
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("100.00"),
            reconciliation_status=MolliePayout.RECON_SLUIT,
            unexplained_amount=Decimal("0.00"),
        )
        resp = self.client.post(_URL, {"settlement_id": "stl_2"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 0)
