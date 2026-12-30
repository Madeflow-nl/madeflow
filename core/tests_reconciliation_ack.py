"""Tests voor `core/models/reconciliation.py::ReconciliationAck`.

Dekt aanmaken, tenant-scoping (`for_tenant` lekt nooit cross-tenant) en de unieke
constraint op (tenant, scope, key).
"""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction

from core.models import AckScope, ReconciliationAck
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class ReconciliationAckModelTests(MadeFlowTestCase):
    """Aanmaken + de unieke constraint binnen één tenant."""

    def test_create_ack(self) -> None:
        """Een ack legt scope, key, bedrag en actor vast."""
        ack = ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="DO2026-05-01-bakkerij",
            accepted_value=Decimal("123.45"),
            reason="Bekende afrondingscent",
            created_by=self.user,
        )
        self.assertEqual(ack.scope, "drift_daily_revenue")
        self.assertEqual(ack.accepted_value, Decimal("123.45"))
        self.assertEqual(ack.created_by, self.user)
        self.assertIsNotNone(ack.created_at)

    def test_second_ack_same_scope_key_raises(self) -> None:
        """Tweede ack op dezelfde (tenant, scope, key) faalt op de constraint."""
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.PAYOUT,
            key="stl_fjht8u",
            accepted_value=Decimal("609.23"),
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReconciliationAck.objects.create(
                tenant=self.tenant,
                scope=AckScope.PAYOUT,
                key="stl_fjht8u",
                accepted_value=Decimal("609.23"),
            )

    def test_same_key_different_scope_allowed(self) -> None:
        """Dezelfde key onder een andere scope is een aparte afwijking."""
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_INVOICE,
            key="42",
            accepted_value=Decimal("10.00"),
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="42",
            accepted_value=Decimal("10.00"),
        )
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 2)


class ReconciliationAckTenantScopingTests(TwoTenantTestCase):
    """`for_tenant` geeft nooit een ack van een andere tenant terug."""

    def test_for_tenant_does_not_leak_cross_tenant(self) -> None:
        """Twee tenants met dezelfde (scope, key): elk ziet alleen de eigen ack."""
        own = ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.PAYOUT,
            key="stl_shared",
            accepted_value=Decimal("100.00"),
        )
        other = ReconciliationAck.objects.create(
            tenant=self.other_tenant,
            scope=AckScope.PAYOUT,
            key="stl_shared",
            accepted_value=Decimal("200.00"),
        )

        own_acks = ReconciliationAck.objects.for_tenant(self.tenant)
        self.assertEqual(list(own_acks), [own])
        self.assertNotIn(other, own_acks)

    def test_same_scope_key_across_tenants_allowed(self) -> None:
        """De constraint is per tenant: dezelfde (scope, key) mag bij een andere tenant."""
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_INVOICE,
            key="MF-2026-0016",
            accepted_value=Decimal("0.01"),
        )
        # Mag niet falen: andere tenant, zelfde scope+key.
        ReconciliationAck.objects.create(
            tenant=self.other_tenant,
            scope=AckScope.DRIFT_INVOICE,
            key="MF-2026-0016",
            accepted_value=Decimal("0.01"),
        )
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.other_tenant).count(), 1)
