"""Borgt de fail-closed schrijf-service van de demo-meter (COMMIT_07a/b groep B):
``record_demo_event`` legt alleen een geldig event vast, is idempotent per type en
breekt nooit een echte flow; ``resolve_invite`` is de tenant-scoped cross-tenant-grendel.
"""

from __future__ import annotations

from core.models import DemoInvite, DemoInviteEvent
from core.services.demo_events import record_demo_event, resolve_invite
from core.test_base import TwoTenantTestCase


class RecordDemoEventTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.invite = DemoInvite.objects.create(
            tenant=self.tenant,
            recipient_email="prospect@example.com",
            recipient_name="Prospect",
        )

    def test_legt_geldig_event_vast(self) -> None:
        event = record_demo_event(
            invite=self.invite, event_type=DemoInviteEvent.Type.CUSTOMER_JOURNEY
        )
        self.assertIsNotNone(event)
        self.assertEqual(self.invite.events.count(), 1)

    def test_idempotent_per_type(self) -> None:
        """Twee keer hetzelfde type = één rij, geen IntegrityError naar buiten."""
        first = record_demo_event(invite=self.invite, event_type="backoffice")
        second = record_demo_event(invite=self.invite, event_type="backoffice")
        self.assertEqual(first, second)
        self.assertEqual(self.invite.events.filter(type="backoffice").count(), 1)

    def test_fail_closed_zonder_invite(self) -> None:
        """Geen demo-context (invite None) = no-op, geen crash en geen rij."""
        self.assertIsNone(record_demo_event(invite=None, event_type="backoffice"))
        self.assertEqual(DemoInviteEvent.objects.count(), 0)

    def test_fail_closed_bij_onbekend_type(self) -> None:
        self.assertIsNone(record_demo_event(invite=self.invite, event_type="verzonnen"))
        self.assertEqual(self.invite.events.count(), 0)

    def test_event_blijft_bij_eigen_invite(self) -> None:
        """Een event op de invite van tenant A duikt niet op bij tenant B."""
        record_demo_event(invite=self.invite, event_type="opened")
        other_invite = DemoInvite.objects.create(
            tenant=self.other_tenant, recipient_email="ander@example.com"
        )
        self.assertEqual(other_invite.events.count(), 0)
        self.assertEqual(self.invite.events.count(), 1)


class ResolveInviteTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.invite = DemoInvite.objects.create(
            tenant=self.tenant, recipient_email="prospect@example.com"
        )

    def test_eigen_tenant_matcht(self) -> None:
        found = resolve_invite(tenant=self.tenant, invite_id=self.invite.pk)
        self.assertEqual(found, self.invite)

    def test_cross_tenant_id_faalt_closed(self) -> None:
        """Misbruik: een id dat naar de invite van een andere tenant wijst -> None."""
        self.assertIsNone(resolve_invite(tenant=self.other_tenant, invite_id=self.invite.pk))

    def test_geen_tenant_of_geen_int_faalt_closed(self) -> None:
        self.assertIsNone(resolve_invite(tenant=None, invite_id=self.invite.pk))
        self.assertIsNone(resolve_invite(tenant=self.tenant, invite_id=None))
        self.assertIsNone(resolve_invite(tenant=self.tenant, invite_id="3"))
