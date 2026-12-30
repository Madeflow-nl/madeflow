"""Instellingen van de agent-ingang: alleen de eigenaar, adres niet in het logboek (ADR-0019)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from api.models import AgentInstelling, AgentLogboek, anker_ontvanger
from api.services import agent_instelling
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})


@override_settings(AGENT_API_ENABLED=True)
class AgentInstellingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)

    def test_eigenaar_zet_ontvanger_en_groet(self) -> None:
        agent_instelling.zet(
            tenant=self.tenant,
            door=self.user,
            anker_ontvanger=" jij@voorbeeld.test ",
            mail_groet="Groet",
        )
        self.assertEqual(anker_ontvanger(self.tenant.pk), "jij@voorbeeld.test")
        self.assertNotIn("jij@voorbeeld.test", str(list(AgentLogboek.objects.values("na"))))

    def test_medewerker_mag_niet(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_EMPLOYEE
        )
        with self.assertRaises(PermissionError):
            agent_instelling.zet(
                tenant=self.tenant, door=self.user, anker_ontvanger="", mail_groet=""
            )

    def test_via_de_kaart(self) -> None:
        resp = self.client.get(URL)
        self.assertContains(resp, "Controlegetal en alarmen naar")
        self.client.post(URL, {"agent_instelling": "1", "anker_ontvanger": "jij@voorbeeld.test"})
        self.assertEqual(
            AgentInstelling.objects.get(tenant=self.tenant).anker_ontvanger, "jij@voorbeeld.test"
        )

    def test_lees_zonder_rij_geeft_leeg(self) -> None:
        self.assertEqual(agent_instelling.lees(self.tenant).anker_ontvanger, "")
