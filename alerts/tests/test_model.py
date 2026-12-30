from __future__ import annotations

from django.test import TestCase

from alerts.models import Alert
from core.models import Tenant


class AlertModelTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_create_alert_with_all_fields(self) -> None:
        alert = Alert.objects.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Recept gewijzigd",
            message="Het recept 'Speltbrood' is aangepast.",
            link="/recipes/1/",
            related_object_type="recipe",
            related_object_id=1,
        )
        self.assertEqual(alert.tenant, self.tenant)
        self.assertEqual(alert.alert_type, "recipe_changed")
        self.assertEqual(alert.title, "Recept gewijzigd")
        self.assertEqual(alert.message, "Het recept 'Speltbrood' is aangepast.")
        self.assertEqual(alert.link, "/recipes/1/")
        self.assertFalse(alert.is_read)
        self.assertIsNotNone(alert.created_at)
        self.assertEqual(alert.related_object_type, "recipe")
        self.assertEqual(alert.related_object_id, 1)

    def test_create_alert_with_defaults(self) -> None:
        alert = Alert.objects.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Test",
            message="Bericht",
        )
        self.assertEqual(alert.link, "")
        self.assertFalse(alert.is_read)
        self.assertEqual(alert.related_object_type, "")
        self.assertIsNone(alert.related_object_id)

    def test_str_representation(self) -> None:
        alert = Alert.objects.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Speltbrood gewijzigd",
            message="Details",
        )
        self.assertEqual(str(alert), "Speltbrood gewijzigd (recipe_changed)")

    def test_ordering_newest_first(self) -> None:
        a1 = Alert.objects.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Eerste",
            message="1",
        )
        a2 = Alert.objects.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Tweede",
            message="2",
        )
        alerts = list(Alert.objects.all())
        self.assertEqual(alerts[0].pk, a2.pk)
        self.assertEqual(alerts[1].pk, a1.pk)
