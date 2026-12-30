"""Tests voor `payments/payout_ack.py::acknowledge_payout`."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.models import ActivityLog, ReconciliationAck, Tenant
from core.test_base import TwoTenantTestCase
from payments.models import MolliePayout
from payments.payout_ack import acknowledge_payout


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


class AcknowledgePayoutTests(TwoTenantTestCase):
    def test_acknowledges_onverklaard(self) -> None:
        _payout(self.tenant, sid="stl_1", unexplained="3.00")
        ack = acknowledge_payout(self.tenant, "stl_1", user=self.user)
        self.assertEqual(ack.scope, "payout")
        self.assertEqual(ack.key, "stl_1")
        self.assertEqual(ack.accepted_value, Decimal("3.00"))  # = huidige unexplained_amount
        self.assertEqual(ack.created_by, self.user)

    def test_logs_activity(self) -> None:
        _payout(self.tenant, sid="stl_1")
        acknowledge_payout(self.tenant, "stl_1", user=self.user)

        entry = (
            ActivityLog.objects.for_tenant(self.tenant).filter(action="payout_verklaard").first()
        )
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.target_type, "payout")
        self.assertEqual(entry.target_label, "stl_1")

    def test_rejects_non_onverklaard(self) -> None:
        for status in (
            MolliePayout.RECON_SLUIT,
            MolliePayout.RECON_BIJZONDERHEDEN,
            MolliePayout.RECON_ONDERWEG,
        ):
            with self.subTest(status=status):
                MolliePayout.objects.filter(tenant=self.tenant, settlement_id="stl_x").delete()
                _payout(self.tenant, sid="stl_x", status=status, unexplained="0.00")
                with self.assertRaises(ValidationError):
                    acknowledge_payout(self.tenant, "stl_x", user=self.user)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 0)

    def test_rejects_other_tenant(self) -> None:
        _payout(self.other_tenant, sid="stl_1")
        with self.assertRaises(ValidationError):
            acknowledge_payout(self.tenant, "stl_1", user=self.user)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.other_tenant).count(), 0)

    def test_idempotent_second_ack_updates(self) -> None:
        payout = _payout(self.tenant, sid="stl_1", unexplained="3.00")
        acknowledge_payout(self.tenant, "stl_1", user=self.user)

        # Het verschil verandert; opnieuw verklaren werkt dezelfde ack bij (geen duplicaat).
        payout.unexplained_amount = Decimal("5.00")
        payout.save(update_fields=["unexplained_amount"])
        acknowledge_payout(self.tenant, "stl_1", user=self.user)

        acks = ReconciliationAck.objects.for_tenant(self.tenant)
        self.assertEqual(acks.count(), 1)
        self.assertEqual(acks.first().accepted_value, Decimal("5.00"))
