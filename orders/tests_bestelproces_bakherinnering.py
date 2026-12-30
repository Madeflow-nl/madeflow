"""De schakelaar "Bakherinnering versturen" op de tab Bestelproces.

``Tenant.baking_reminder_enabled`` uit = geen enkele bakherinnering voor deze
bakkerij (``notifications/services/preferences.py``).
"""

from __future__ import annotations

from django.urls import reverse

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})


class BakherinneringOpslaanTests(MadeFlowTestCase):
    def _tenant(self) -> Tenant:
        return Tenant.objects.get(pk=self.tenant.pk)

    def test_staat_standaard_aan_en_wordt_getoond(self) -> None:
        self.assertTrue(self.tenant.baking_reminder_enabled)
        response = self.client.get(URL)
        self.assertContains(response, 'name="baking_reminder_enabled"')
        self.assertContains(response, "Bakherinnering versturen")

    def test_uitzetten_wordt_opgeslagen_en_gelogd(self) -> None:
        self.client.post(URL, {"order_cutoff_days": "1", "extra_telt_in_limiet": "on"})
        self.assertFalse(self._tenant().baking_reminder_enabled)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").latest("pk")
        self.assertEqual(log.changes, {"baking_reminder_enabled": {"old": True, "new": False}})

    def test_aanzetten_wordt_opgeslagen(self) -> None:
        self.tenant.baking_reminder_enabled = False
        self.tenant.save(update_fields=["baking_reminder_enabled"])
        self.client.post(
            URL,
            {
                "order_cutoff_days": "1",
                "extra_telt_in_limiet": "on",
                "baking_reminder_enabled": "on",
            },
        )
        self.assertTrue(self._tenant().baking_reminder_enabled)


class BakherinneringTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_houdt_haar_vlag(self) -> None:
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertFalse(Tenant.objects.get(pk=self.tenant.pk).baking_reminder_enabled)
        self.assertTrue(Tenant.objects.get(pk=self.other_tenant.pk).baking_reminder_enabled)
