"""Borgt het meter-fundament van de demo-brug (COMMIT_06 groep B): DemoInvite is
tenant-scoped, de events zijn idempotent per type en dragen geen PII.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.models import DemoInvite, DemoInviteEvent
from core.test_base import TwoTenantTestCase


class DemoInviteModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.invite = DemoInvite.objects.create(
            tenant=self.tenant,
            recipient_email="prospect@example.com",
            recipient_name="Prospect",
            versie=DemoInvite.Versie.PROSPECT,
        )
        self.other_invite = DemoInvite.objects.create(
            tenant=self.other_tenant,
            recipient_email="andere@example.com",
            versie=DemoInvite.Versie.WEBSITE,
        )

    def test_for_tenant_lekt_geen_vreemde_invite(self) -> None:
        """Misbruik-scenario: een tenant mag via de manager nooit de invite van een
        andere tenant zien."""
        mine = list(DemoInvite.objects.for_tenant(self.tenant))
        self.assertEqual(mine, [self.invite])
        self.assertNotIn(self.other_invite, mine)

        theirs = list(DemoInvite.objects.for_tenant(self.other_tenant))
        self.assertEqual(theirs, [self.other_invite])

    def test_event_is_idempotent_per_type(self) -> None:
        """Dubbel hetzelfde event-type op één invite levert geen tweede rij op."""
        DemoInviteEvent.objects.create(
            invite=self.invite,
            type=DemoInviteEvent.Type.OPENED,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            DemoInviteEvent.objects.create(
                invite=self.invite,
                type=DemoInviteEvent.Type.OPENED,
            )
        self.assertEqual(
            self.invite.events.filter(type=DemoInviteEvent.Type.OPENED).count(),
            1,
        )

    def test_verschillende_types_naast_elkaar(self) -> None:
        """De drie meter-events kunnen los van elkaar aan dezelfde invite hangen."""
        for event_type in (
            DemoInviteEvent.Type.OPENED,
            DemoInviteEvent.Type.CUSTOMER_JOURNEY,
            DemoInviteEvent.Type.BACKOFFICE,
        ):
            DemoInviteEvent.objects.create(invite=self.invite, type=event_type)
        self.assertEqual(self.invite.events.count(), 3)

    def test_event_draagt_geen_pii(self) -> None:
        """Borging: een event bevat alleen type + tijdstip, geen e-mail/naam-velden."""
        field_names = {f.name for f in DemoInviteEvent._meta.get_fields()}
        for pii in ("email", "recipient_email", "name", "recipient_name", "message"):
            self.assertNotIn(pii, field_names)
