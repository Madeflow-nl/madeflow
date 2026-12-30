from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import models
from django.test import Client, TestCase

from alerts.models import Alert
from alerts.services import AlertService
from core.models import Tenant, TenantStaff


class AlertAPITestBase(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="test1234")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="test1234")

        self.a1 = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Alert een",
            message="Eerste melding",
            link="/recipes/1/",
            related_object_type="recipe",
            related_object_id=1,
        )
        self.a2 = AlertService.create(
            tenant=self.tenant,
            alert_type="recipe_changed",
            title="Alert twee",
            message="Tweede melding",
        )


class UnreadAlertsAPITest(AlertAPITestBase):
    def test_unread_returns_json_list(self) -> None:
        resp = self.client.get("/api/alerts/unread/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data), 2)

    def test_unread_json_shape(self) -> None:
        resp = self.client.get("/api/alerts/unread/")
        data = resp.json()
        alert = data[0]  # newest first
        expected_keys = {
            "id",
            "alert_type",
            "title",
            "message",
            # Echte taal van de getoonde tekst (COMMIT_86).
            "language",
            "link",
            "created_at",
            "related_object_type",
            "related_object_id",
            "dismissible",
        }
        self.assertEqual(set(alert.keys()), expected_keys)

    def test_unread_dismissible_flag(self) -> None:
        # Gewone alert is wegklikbaar; een systeem-gestuurde alert niet.
        AlertService.create(
            tenant=self.tenant,
            alert_type="mail_dead_letter",
            title="1 mail niet verstuurd",
            message="Systeem-gestuurd",
            link="/notifications/niet-verzonden/",
        )
        resp = self.client.get("/api/alerts/unread/")
        by_type = {a["alert_type"]: a["dismissible"] for a in resp.json()}
        self.assertTrue(by_type["recipe_changed"])
        self.assertFalse(by_type["mail_dead_letter"])

    def test_unread_newest_first(self) -> None:
        # Forceer een tie: gelijke created_at, zodat alleen de -id tiebreaker de
        # volgorde bepaalt. Zonder tiebreaker is de volgorde bij gelijke timestamps
        # ongedefinieerd (Postgres) en leunt de test op een toevallige insert-volgorde.
        Alert.objects.filter(pk__in=[self.a1.pk, self.a2.pk]).update(created_at=self.a1.created_at)
        resp = self.client.get("/api/alerts/unread/")
        data = resp.json()
        # Hoogste pk eerst dankzij de -id tiebreaker (a2 is na a1 aangemaakt).
        self.assertEqual(data[0]["id"], self.a2.id)
        self.assertEqual(data[1]["id"], self.a1.id)

    def test_login_required(self) -> None:
        anon = Client()
        resp = anon.get("/api/alerts/unread/")
        self.assertEqual(resp.status_code, 302)


class MarkAlertReadAPITest(AlertAPITestBase):
    def test_mark_read_returns_ok(self) -> None:
        resp = self.client.post(f"/api/alerts/{self.a1.id}/read/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])

    def test_mark_read_sets_is_read(self) -> None:
        self.client.post(f"/api/alerts/{self.a1.id}/read/")
        self.a1.refresh_from_db()
        self.assertTrue(self.a1.is_read)

    def test_mark_read_404_nonexistent(self) -> None:
        resp = self.client.post("/api/alerts/99999/read/")
        self.assertEqual(resp.status_code, 404)

    def test_mark_read_system_managed_is_noop(self) -> None:
        # Een directe API-call mag een systeem-gestuurde alert niet wegdrukken.
        system = AlertService.create(
            tenant=self.tenant,
            alert_type="mail_dead_letter",
            title="1 mail niet verstuurd",
            message="Systeem-gestuurd",
            link="/notifications/niet-verzonden/",
        )
        resp = self.client.post(f"/api/alerts/{system.id}/read/")
        self.assertEqual(resp.status_code, 200)
        system.refresh_from_db()
        self.assertFalse(system.is_read)

    def test_mark_read_login_required(self) -> None:
        anon = Client()
        resp = anon.post(f"/api/alerts/{self.a1.id}/read/")
        self.assertEqual(resp.status_code, 302)


class MarkAllReadAPITest(AlertAPITestBase):
    def test_mark_all_read_returns_count(self) -> None:
        resp = self.client.post("/api/alerts/read-all/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 2)

    def test_mark_all_read_clears_unread(self) -> None:
        self.client.post("/api/alerts/read-all/")
        resp = self.client.get("/api/alerts/unread/")
        self.assertEqual(len(resp.json()), 0)

    def test_mark_all_read_login_required(self) -> None:
        anon = Client()
        resp = anon.post("/api/alerts/read-all/")
        self.assertEqual(resp.status_code, 302)


class AlertAPITenantIsolationTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.other_tenant = Tenant(name="Other Bakery", slug="other-bakery")
        models.Model.save(self.other_tenant, force_insert=True)

        self.user = User.objects.create_user(username="baker", password="test1234")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="test1234")

        self.other_alert = AlertService.create(
            tenant=self.other_tenant,
            alert_type="recipe_changed",
            title="Other tenant alert",
            message="Niet zichtbaar",
        )

    def test_cannot_mark_other_tenant_alert(self) -> None:
        with patch.object(Tenant, "load", return_value=self.tenant):
            resp = self.client.post(f"/api/alerts/{self.other_alert.id}/read/")
        self.assertEqual(resp.status_code, 404)

    def test_unread_excludes_other_tenant(self) -> None:
        with patch.object(Tenant, "load", return_value=self.tenant):
            resp = self.client.get("/api/alerts/unread/")
        data = resp.json()
        self.assertEqual(len(data), 0)
