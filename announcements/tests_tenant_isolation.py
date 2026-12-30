from __future__ import annotations

from datetime import date

from announcements.models import Announcement
from core.test_base import TwoTenantTestCase


class AnnouncementTenantIsolationTests(TwoTenantTestCase):
    def test_announcements_are_tenant_scoped(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="A1",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            show_on_website=True,
        )
        Announcement.objects.create(
            tenant=self.tenant,
            title="A2",
            body="Body",
            start_date=date(2026, 5, 11),
            end_date=date(2026, 5, 21),
            show_in_invoice=True,
        )

        self.assertEqual(Announcement.objects.filter(tenant=self.tenant).count(), 2)
        self.assertEqual(
            Announcement.objects.filter(tenant=self.other_tenant).count(),
            0,
        )
