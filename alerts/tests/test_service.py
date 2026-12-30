from __future__ import annotations

from django.db import models
from django.test import TestCase

from alerts.models import Alert
from alerts.services import SYSTEM_MANAGED_ALERT_TYPES, AlertService
from core.models import Tenant


class AlertServiceCreateTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_create_returns_alert(self) -> None:
        alert = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Nieuw recept",
            message="Details hier",
            link="/recipes/5/",
            related_object_type="recipe",
            related_object_id=5,
        )
        self.assertIsInstance(alert, Alert)
        self.assertEqual(alert.title, "Nieuw recept")
        self.assertEqual(alert.tenant, self.tenant)

    def test_create_with_defaults(self) -> None:
        alert = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Test",
            message="Msg",
        )
        self.assertEqual(alert.link, "")
        self.assertEqual(alert.related_object_type, "")
        self.assertIsNone(alert.related_object_id)


class AlertServiceReadTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.a1 = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Alert 1",
            message="Msg 1",
        )
        self.a2 = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Alert 2",
            message="Msg 2",
        )

    def test_unread_count(self) -> None:
        self.assertEqual(AlertService.unread_count(self.tenant), 2)

    def test_unread_count_excludes_read(self) -> None:
        AlertService.mark_read(self.a1.id, self.tenant)
        self.assertEqual(AlertService.unread_count(self.tenant), 1)

    def test_mark_read_sets_is_read(self) -> None:
        AlertService.mark_read(self.a1.id, self.tenant)
        self.a1.refresh_from_db()
        self.assertTrue(self.a1.is_read)

    def test_mark_all_read_returns_count(self) -> None:
        count = AlertService.mark_all_read(self.tenant)
        self.assertEqual(count, 2)
        self.assertEqual(AlertService.unread_count(self.tenant), 0)

    def test_mark_all_read_idempotent(self) -> None:
        AlertService.mark_all_read(self.tenant)
        count = AlertService.mark_all_read(self.tenant)
        self.assertEqual(count, 0)

    def test_unread_list_newest_first(self) -> None:
        alerts = list(AlertService.unread_list(self.tenant))
        self.assertEqual(len(alerts), 2)
        self.assertEqual(alerts[0].pk, self.a2.pk)
        self.assertEqual(alerts[1].pk, self.a1.pk)

    def test_unread_list_respects_limit(self) -> None:
        alerts = list(AlertService.unread_list(self.tenant, limit=1))
        self.assertEqual(len(alerts), 1)

    def test_unread_list_excludes_read(self) -> None:
        AlertService.mark_read(self.a1.id, self.tenant)
        alerts = list(AlertService.unread_list(self.tenant))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].pk, self.a2.pk)


class AlertServiceSystemManagedDismissTest(TestCase):
    """Systeem-gestuurde alerts mogen niet via een gebruiker-dismiss verdwijnen.

    Achtergrond: het HTTP 401/403/5xx-mailalarm hangt aan deze types. Werden ze
    wegklikbaar behandeld, dan verdween de melding terwijl de mail nog onverzonden
    in de dead-letter stond (de bug die we vonden bij het 401-incident).
    """

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.normal = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Gewoon",
            message="Wegklikbaar",
        )
        self.system = AlertService.create(
            tenant=self.tenant,
            alert_type="mail_dead_letter",
            title="2 mails niet verstuurd",
            message="Systeem-gestuurd",
            link="/notifications/niet-verzonden/",
        )

    def test_mark_read_skips_system_managed(self) -> None:
        AlertService.mark_read(self.system.id, self.tenant)
        self.system.refresh_from_db()
        self.assertFalse(self.system.is_read)

    def test_mark_read_still_marks_normal(self) -> None:
        AlertService.mark_read(self.normal.id, self.tenant)
        self.normal.refresh_from_db()
        self.assertTrue(self.normal.is_read)

    def test_mark_all_read_keeps_system_managed_unread(self) -> None:
        count = AlertService.mark_all_read(self.tenant)
        self.assertEqual(count, 1)  # alleen de gewone alert
        self.system.refresh_from_db()
        self.normal.refresh_from_db()
        self.assertFalse(self.system.is_read)
        self.assertTrue(self.normal.is_read)

    def test_is_dismissible_false_for_every_system_type(self) -> None:
        for alert_type in SYSTEM_MANAGED_ALERT_TYPES:
            self.assertFalse(AlertService.is_dismissible(alert_type), alert_type)

    def test_is_dismissible_true_for_one_off_types(self) -> None:
        for alert_type in ("recipe_changed", "email_failed", "email_hard_bounce"):
            self.assertTrue(AlertService.is_dismissible(alert_type), alert_type)


class AlertServiceTenantIsolationTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        # Bypass singleton save() to create a second tenant for isolation test
        self.other_tenant = Tenant(name="Other Bakery", slug="other-bakery")
        models.Model.save(self.other_tenant, force_insert=True)

        self.alert_own = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Own alert",
            message="Eigen tenant",
        )
        self.alert_other = AlertService.create(
            tenant=self.other_tenant,
            alert_type="recipe_changed",
            title="Other alert",
            message="Andere tenant",
        )

    def test_unread_count_only_own_tenant(self) -> None:
        self.assertEqual(AlertService.unread_count(self.tenant), 1)
        self.assertEqual(AlertService.unread_count(self.other_tenant), 1)

    def test_unread_list_only_own_tenant(self) -> None:
        own_alerts = list(AlertService.unread_list(self.tenant))
        self.assertEqual(len(own_alerts), 1)
        self.assertEqual(own_alerts[0].title, "Own alert")

    def test_mark_read_only_own_tenant(self) -> None:
        AlertService.mark_read(self.alert_other.id, self.tenant)
        self.alert_other.refresh_from_db()
        self.assertFalse(self.alert_other.is_read)

    def test_mark_all_read_only_own_tenant(self) -> None:
        AlertService.mark_all_read(self.tenant)
        self.assertEqual(AlertService.unread_count(self.other_tenant), 1)
