"""Tests voor de ack-bewuste payout-telling (FASE 2 C2).

Een verklaarde-onveranderde onverklaarde payout telt niet mee in de `payout_mismatch`-alert
(count/totaal) of het patroon-alarm. Tijd bevroren (wo 2026-05-06) voor een vast kalenderjaar.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from alerts.models import Alert
from core.models import AckScope, ReconciliationAck, Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from payments.models import MolliePayout
from payments.payout_ack import acked_payout_keys, is_payout_acked
from payments.payout_classify import _is_escalated, classify_payouts_for_tenant


class _Base(FrozenTimeMixin, TwoTenantTestCase):
    def _built(
        self,
        tenant: Tenant,
        *,
        sid: str,
        status: str = MolliePayout.RECON_ONVERKLAARD,
        unexplained: str = "3.00",
        month: int = 3,
    ) -> MolliePayout:
        """Payout met de status/het verschil direct gezet (voor de helper-units)."""
        return MolliePayout.objects.create(
            tenant=tenant,
            settlement_id=sid,
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("100.00"),
            reconciliation_status=status,
            unexplained_amount=Decimal(unexplained),
            settled_at=timezone.make_aware(datetime(2026, month, 1, 12, 0)),
        )

    def _classify_input(self, tenant: Tenant, *, sid: str, net: str = "100.00") -> MolliePayout:
        """Payout met alleen ruwe inputs; classify_payout leidt de status af (net -> onverklaard)."""
        return MolliePayout.objects.create(
            tenant=tenant,
            settlement_id=sid,
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal(net),
            settled_at=timezone.make_aware(datetime(2026, 3, 1, 12, 0)),
        )

    def _ack(self, tenant: Tenant, sid: str, amount: str) -> ReconciliationAck:
        return ReconciliationAck.objects.create(
            tenant=tenant, scope=AckScope.PAYOUT, key=sid, accepted_value=Decimal(amount)
        )

    def _open_alert(self) -> Any:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type="payout_mismatch", is_read=False
        ).first()


class AckedPayoutKeysTests(_Base):
    def test_returns_tenant_payout_acks(self) -> None:
        self._ack(self.tenant, "stl_1", "3.00")
        self.assertEqual(acked_payout_keys(self.tenant), {"stl_1": Decimal("3.00")})

    def test_excludes_other_tenant(self) -> None:
        self._ack(self.other_tenant, "stl_1", "3.00")
        self.assertEqual(acked_payout_keys(self.tenant), {})

    def test_query_budget_one_query(self) -> None:
        self._ack(self.tenant, "stl_1", "3.00")
        with self.assertNumQueries(1):
            acked_payout_keys(self.tenant)


class IsPayoutAckedTests(_Base):
    def test_matching_amount_acked(self) -> None:
        payout = self._built(self.tenant, sid="stl_1", unexplained="3.00")
        self.assertTrue(is_payout_acked(payout, {"stl_1": Decimal("3.00")}))

    def test_other_amount_not_acked(self) -> None:
        payout = self._built(self.tenant, sid="stl_1", unexplained="3.00")
        self.assertFalse(is_payout_acked(payout, {"stl_1": Decimal("5.00")}))

    def test_non_onverklaard_not_acked(self) -> None:
        payout = self._built(
            self.tenant, sid="stl_1", status=MolliePayout.RECON_SLUIT, unexplained="0.00"
        )
        self.assertFalse(is_payout_acked(payout, {"stl_1": Decimal("0.00")}))


class EscalationAckAwareTests(_Base):
    def test_two_onverklaard_escalates_without_ack(self) -> None:
        p1 = self._built(self.tenant, sid="stl_1", unexplained="3.00", month=4)
        p2 = self._built(self.tenant, sid="stl_2", unexplained="3.00", month=3)
        self.assertTrue(_is_escalated([p1, p2], {}))

    def test_acked_excluded_from_escalation(self) -> None:
        p1 = self._built(self.tenant, sid="stl_1", unexplained="3.00", month=4)
        p2 = self._built(self.tenant, sid="stl_2", unexplained="3.00", month=3)
        acked = {"stl_1": Decimal("3.00"), "stl_2": Decimal("3.00")}
        self.assertFalse(_is_escalated([p1, p2], acked))


class ClassifyAckAwareTests(_Base):
    def test_acked_excluded_from_alert(self) -> None:
        self._classify_input(self.tenant, sid="stl_1", net="100.00")
        self._ack(self.tenant, "stl_1", "100.00")  # = het verschil dat classify berekent
        classify_payouts_for_tenant(self.tenant)
        self.assertIsNone(self._open_alert())

    def test_unacked_still_alerts(self) -> None:
        self._classify_input(self.tenant, sid="stl_1", net="100.00")
        classify_payouts_for_tenant(self.tenant)
        self.assertIsNotNone(self._open_alert())

    def test_ack_on_other_amount_still_alerts(self) -> None:
        self._classify_input(self.tenant, sid="stl_1", net="100.00")
        self._ack(self.tenant, "stl_1", "50.00")  # ander bedrag dan de berekende 100
        classify_payouts_for_tenant(self.tenant)
        self.assertIsNotNone(self._open_alert())
