"""De schakelaar "Extra telt mee in je limieten" op de tab Bestelproces.

``Tenant.extra_telt_in_limiet`` bepaalt of de extra uit de productiematrix van
de dag-, week- en periodelimiet afgaat (``docs/features/productie-quickview.md``).
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.urls import reverse

from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})


class ExtraTeltInLimietOpslaanTests(MadeFlowTestCase):
    def _tenant(self) -> Tenant:
        return Tenant.objects.get(pk=self.tenant.pk)

    def test_staat_standaard_aan_en_wordt_getoond(self) -> None:
        self.assertTrue(self.tenant.extra_telt_in_limiet)
        response = self.client.get(URL)
        self.assertContains(response, 'name="extra_telt_in_limiet"')
        self.assertContains(response, "Extra telt mee in je limieten")

    def test_uitzetten_wordt_opgeslagen_en_gelogd(self) -> None:
        self.client.post(URL, {"order_cutoff_days": "1", "baking_reminder_enabled": "on"})
        self.assertFalse(self._tenant().extra_telt_in_limiet)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").latest("pk")
        self.assertEqual(log.changes, {"extra_telt_in_limiet": {"old": True, "new": False}})

    def test_aanzetten_wordt_opgeslagen(self) -> None:
        self.tenant.extra_telt_in_limiet = False
        self.tenant.save(update_fields=["extra_telt_in_limiet"])
        self.client.post(URL, {"order_cutoff_days": "1", "extra_telt_in_limiet": "on"})
        self.assertTrue(self._tenant().extra_telt_in_limiet)

    def test_ongewijzigd_logt_geen_wijziging_van_de_vlag(self) -> None:
        self.client.post(
            URL,
            {
                "order_cutoff_days": "1",
                "extra_telt_in_limiet": "on",
                "baking_reminder_enabled": "on",
            },
        )
        log = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").latest("pk")
        self.assertFalse(log.changes)

    def test_bakker_kan_de_schakelaar_niet_omzetten(self) -> None:
        bakker = User.objects.create_user(username="bakker", password="x")
        TenantStaff.objects.create(user=bakker, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        self.client.force_login(bakker)
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertTrue(self._tenant().extra_telt_in_limiet)


class ExtraTeltInLimietTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_houdt_haar_vlag(self) -> None:
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertFalse(Tenant.objects.get(pk=self.tenant.pk).extra_telt_in_limiet)
        self.assertTrue(Tenant.objects.get(pk=self.other_tenant.pk).extra_telt_in_limiet)
