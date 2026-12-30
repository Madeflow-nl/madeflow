"""Tests voor `payments/forms.py::PayoutAckForm` (buitendeur payout-verklaren)."""

from __future__ import annotations

from decimal import Decimal

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from payments.forms import PayoutAckForm
from payments.models import MolliePayout


def _payout(
    tenant: Tenant,
    *,
    sid: str = "stl_1",
    status: str = MolliePayout.RECON_ONVERKLAARD,
    unexplained: str = "3.00",
) -> MolliePayout:
    return MolliePayout.objects.create(
        tenant=tenant,
        settlement_id=sid,
        status=MolliePayout.STATUS_PAIDOUT,
        net_amount=Decimal("100.00"),
        reconciliation_status=status,
        unexplained_amount=Decimal(unexplained),
    )


class PayoutAckFormTests(TwoTenantTestCase):
    def test_valid_onverklaard(self) -> None:
        payout = _payout(self.tenant, sid="stl_1")
        form = PayoutAckForm({"settlement_id": "stl_1"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.payout, payout)

    def test_rejects_non_onverklaard(self) -> None:
        for status in (
            MolliePayout.RECON_SLUIT,
            MolliePayout.RECON_BIJZONDERHEDEN,
            MolliePayout.RECON_ONDERWEG,
        ):
            with self.subTest(status=status):
                MolliePayout.objects.filter(tenant=self.tenant, settlement_id="stl_x").delete()
                _payout(self.tenant, sid="stl_x", status=status, unexplained="0.00")
                form = PayoutAckForm({"settlement_id": "stl_x"}, tenant=self.tenant)
                self.assertFalse(form.is_valid())

    def test_rejects_nonexistent(self) -> None:
        form = PayoutAckForm({"settlement_id": "stl_does_not_exist"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_rejects_other_tenant(self) -> None:
        _payout(self.other_tenant, sid="stl_1")
        form = PayoutAckForm({"settlement_id": "stl_1"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
