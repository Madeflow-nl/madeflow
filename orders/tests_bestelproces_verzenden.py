"""Kaart "Bezorgen en verzenden" op de tab Bestelproces (docs/features/verzenden-per-post.md)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.urls import reverse

from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})
VERSTUREN = {
    "order_cutoff_days": "1",
    "bezorgdag_kiezen": "versturen",
    "verzenden_kaart": "1",
    "verzenddagen": ["1", "2", "4"],
    "baking_reminder_enabled": "on",
}


class VerzendenOpslaanTests(MadeFlowTestCase):
    def _tenant(self) -> Tenant:
        return Tenant.objects.get(pk=self.tenant.pk)

    def test_kaart_wordt_getoond_met_huidige_stand(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, "Bezorgen en verzenden")
        self.assertContains(response, 'name="verzenddagen"', count=7)
        self.assertEqual(response.context["bezorgdag_keuze"], "kiezen")

    def test_versturen_wordt_opgeslagen_en_gelogd(self) -> None:
        self.client.post(URL, VERSTUREN)
        tenant = self._tenant()
        self.assertFalse(tenant.bezorgdag_kiezen)
        self.assertEqual(tenant.verzenddagen, [1, 2, 4])
        log = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").latest("pk")
        self.assertEqual(
            log.changes,
            {
                "extra_telt_in_limiet": {"old": True, "new": False},
                "bezorgdag_kiezen": {"old": True, "new": False},
                "verzenddagen": {"old": [1, 2, 3, 4, 5], "new": [1, 2, 4]},
            },
        )

    def test_post_zonder_nieuwe_velden_laat_ze_staan(self) -> None:
        self.tenant.bezorgdag_kiezen = False
        self.tenant.verzenddagen = [2]
        self.tenant.save(update_fields=["bezorgdag_kiezen", "verzenddagen"])
        self.client.post(URL, {"order_cutoff_days": "1"})
        tenant = self._tenant()
        self.assertFalse(tenant.bezorgdag_kiezen)
        self.assertEqual(tenant.verzenddagen, [2])

    def test_versturen_zonder_dagen_niet_opgeslagen(self) -> None:
        self.client.post(URL, {**VERSTUREN, "verzenddagen": []})
        tenant = self._tenant()
        self.assertTrue(tenant.bezorgdag_kiezen)
        self.assertEqual(tenant.verzenddagen, [1, 2, 3, 4, 5])

    def test_vangnet_tenant_clean(self) -> None:
        self.tenant.bezorgdag_kiezen = False
        self.tenant.verzenddagen = []
        with self.assertRaises(ValidationError) as ctx:
            self.tenant.full_clean()
        self.assertIn("verzenddagen", ctx.exception.message_dict)

    def test_winkel_direct_open_opgeslagen_en_gelogd(self) -> None:
        self.client.post(
            URL,
            {
                "order_cutoff_days": "1",
                "extra_telt_in_limiet": "on",
                "baking_reminder_enabled": "on",
                "webshop_opening": "winkel",
            },
        )
        self.assertFalse(self._tenant().webshop_dag_vooraf)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").latest("pk")
        self.assertEqual(log.changes, {"webshop_dag_vooraf": {"old": True, "new": False}})

    def test_winkel_direct_open_ontbreekt_ongewijzigd(self) -> None:
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save(update_fields=["webshop_dag_vooraf"])
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertFalse(self._tenant().webshop_dag_vooraf)

    def test_winkel_ongeldige_keuze_geweigerd(self) -> None:
        self.client.post(URL, {"order_cutoff_days": "1", "webshop_opening": "raar"})
        self.assertTrue(self._tenant().webshop_dag_vooraf)

    def test_bakker_kan_niet_omzetten(self) -> None:
        bakker = User.objects.create_user(username="bakker", password="x")
        TenantStaff.objects.create(user=bakker, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        self.client.force_login(bakker)
        self.client.post(URL, VERSTUREN)
        self.assertTrue(self._tenant().bezorgdag_kiezen)

    def test_niet_ingelogd_geweigerd(self) -> None:
        self.client.logout()
        self.client.post(URL, VERSTUREN)
        self.assertTrue(self._tenant().bezorgdag_kiezen)


class VerzendenTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_houdt_haar_instelling(self) -> None:
        self.client.post(URL, VERSTUREN)
        self.assertFalse(Tenant.objects.get(pk=self.tenant.pk).bezorgdag_kiezen)
        other = Tenant.objects.get(pk=self.other_tenant.pk)
        self.assertTrue(other.bezorgdag_kiezen)
        self.assertEqual(other.verzenddagen, [1, 2, 3, 4, 5])
