"""``log_inkoop``: elke inkoop-schrijfactie een logboekregel in domein inkoop (ADR-0019 Regel 8)."""

from __future__ import annotations

from api.models import AgentLogboek, AgentScope
from api.services.agent_inkoop_log import log_inkoop
from api.services.agent_logboek import LogboekFout, controleer_keten
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase


class LogInkoopTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.token = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Inkoop Mac",
            scopes=[AgentScope.INKOOP_LEZEN.value, AgentScope.INKOOP_SCHRIJVEN.value],
            dagen=30,
        ).token

    def test_schrijfactie_geeft_regel_in_domein_inkoop(self) -> None:
        regel = log_inkoop(
            self.token,
            "levering_bevestigen",
            17,
            {"status": "concept"},
            {"status": "bevestigd"},
            AgentLogboek.Uitkomst.GELUKT,
        )

        self.assertEqual(regel.domein, "inkoop")
        self.assertEqual((regel.object_type, regel.object_id), ("levering", "17"))
        self.assertEqual(regel.sleutel_id, self.token.pk)
        self.assertEqual(regel.maker_id, self.user.pk)
        self.assertIsNone(controleer_keten(self.tenant))

    def test_zonder_levering_blijft_het_object_leeg(self) -> None:
        regel = log_inkoop(
            self.token, "bon_aanbieden", None, None, None, AgentLogboek.Uitkomst.GEWEIGERD
        )

        self.assertEqual((regel.object_type, regel.object_id), ("", ""))

    def test_mailadres_in_de_regel_wordt_geweigerd(self) -> None:
        with self.assertRaises(LogboekFout):
            log_inkoop(
                self.token,
                "levering_bevestigen",
                17,
                None,
                {"opmerking": "bel inkoop@example.com"},
                AgentLogboek.Uitkomst.GELUKT,
            )
        self.assertFalse(AgentLogboek.objects.exists())

    def test_regel_landt_bij_de_tenant_van_de_sleutel(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-inkoop-log")

        log_inkoop(self.token, "levering_herlezen", 3, None, None, AgentLogboek.Uitkomst.GELUKT)

        self.assertEqual(AgentLogboek.objects.filter(tenant=self.tenant).count(), 1)
        self.assertFalse(AgentLogboek.objects.filter(tenant=ander).exists())
