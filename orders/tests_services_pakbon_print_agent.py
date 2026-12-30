"""Tests voor uitgifte, lookup en intrekking van pakbon-print-agent-credentials."""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock, patch

from core.models import ActivityLog
from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import PakbonPrintAgent
from orders.services.pakbon_print_agent import (
    get_active_pakbon_print_agent,
    hash_pakbon_print_secret,
    is_well_formed_pakbon_print_secret,
    issue_pakbon_print_credential,
    revoke_pakbon_print_credential,
)

_ENTROPY_A = "A" * 43
_ENTROPY_B = "B" * 43
_SECRET_RE = re.compile(r"^pba_[A-Za-z0-9_-]{43}$")
_TOKEN_URLSAFE = "orders.services.pakbon_print_agent.secrets.token_urlsafe"


class PakbonPrintCredentialIssueTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Uitgifte toont het secret eenmaal en bewaart alleen de hash."""

    @patch(_TOKEN_URLSAFE)
    def test_issue_geeft_goed_gevormd_secret_en_trimt_label(self, token_urlsafe: MagicMock) -> None:
        token_urlsafe.return_value = _ENTROPY_A

        issued = issue_pakbon_print_credential(
            tenant=self.tenant, label="  bakkerij-korenschoof  ", actor=self.user
        )

        token_urlsafe.assert_called_once_with(32)
        self.assertEqual(issued.raw_secret, f"pba_{_ENTROPY_A}")
        self.assertRegex(issued.raw_secret, _SECRET_RE)
        self.assertEqual(issued.agent.label, "bakkerij-korenschoof")
        self.assertEqual(issued.agent.tenant_id, self.tenant.pk)

    @patch(_TOKEN_URLSAFE)
    def test_database_bewaart_alleen_sha256_hash(self, token_urlsafe: MagicMock) -> None:
        token_urlsafe.return_value = _ENTROPY_A
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij-korenschoof")

        stored = PakbonPrintAgent.objects.for_tenant(self.tenant).get(pk=issued.agent.pk)

        self.assertEqual(stored.token_hash, hash_pakbon_print_secret(issued.raw_secret))
        self.assertEqual(len(stored.token_hash), 64)
        self.assertNotIn(issued.raw_secret, stored.token_hash)
        self.assertIsNone(stored.revoked_at)

    @patch(_TOKEN_URLSAFE)
    def test_returnobject_repr_lekt_secret_of_hash_niet(self, token_urlsafe: MagicMock) -> None:
        token_urlsafe.return_value = _ENTROPY_A
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij-korenschoof")

        rendered = repr(issued)

        self.assertNotIn(issued.raw_secret, rendered)
        self.assertNotIn(issued.agent.token_hash, rendered)
        self.assertIn("bakkerij-korenschoof", rendered)

    @patch(_TOKEN_URLSAFE)
    def test_issue_schrijft_een_activitylog_zonder_secret_of_hash(
        self, token_urlsafe: MagicMock
    ) -> None:
        token_urlsafe.return_value = _ENTROPY_A
        issued = issue_pakbon_print_credential(
            tenant=self.tenant, label="bakkerij-korenschoof", actor=self.user
        )

        entries = ActivityLog.objects.for_tenant(self.tenant).filter(
            action="pakbon_print_agent_created"
        )
        self.assertEqual(entries.count(), 1)
        entry = entries.get()
        serialized = json.dumps(entry.__dict__, default=str, sort_keys=True)

        self.assertEqual(entry.target_type, "pakbon_print_agent")
        self.assertEqual(entry.target_id, issued.agent.pk)
        self.assertEqual(entry.target_label, "bakkerij-korenschoof")
        self.assertNotIn(issued.raw_secret, serialized)
        self.assertNotIn(issued.agent.token_hash, serialized)

    def test_leeg_label_faalt_zonder_write(self) -> None:
        with self.assertRaisesMessage(ValueError, "Een label voor de print-agent is verplicht."):
            issue_pakbon_print_credential(tenant=self.tenant, label="   ")

        self.assertFalse(PakbonPrintAgent.objects.for_tenant(self.tenant).exists())
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="pakbon_print_agent_created")
            .exists()
        )

    def test_dubbel_actief_label_binnen_tenant_wordt_geweigerd(self) -> None:
        issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij-korenschoof")

        with self.assertRaises(ValueError) as ctx:
            issue_pakbon_print_credential(tenant=self.tenant, label=" bakkerij-korenschoof ")

        self.assertIn("bakkerij-korenschoof", str(ctx.exception))
        self.assertEqual(PakbonPrintAgent.objects.for_tenant(self.tenant).count(), 1)

    def test_zelfde_label_bij_andere_tenant_mag_met_eigen_secret(self) -> None:
        first = issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij")
        second = issue_pakbon_print_credential(tenant=self.other_tenant, label="bakkerij")

        self.assertEqual(second.agent.tenant_id, self.other_tenant.pk)
        self.assertNotEqual(first.raw_secret, second.raw_secret)
        self.assertRegex(second.raw_secret, _SECRET_RE)

    def test_zelfde_label_na_intrekken_mag_weer(self) -> None:
        first = issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij-korenschoof")
        self.assertTrue(revoke_pakbon_print_credential(tenant=self.tenant, agent_id=first.agent.pk))

        second = issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij-korenschoof")

        self.assertNotEqual(first.agent.pk, second.agent.pk)
        self.assertEqual(
            PakbonPrintAgent.objects.for_tenant(self.tenant)
            .filter(label="bakkerij-korenschoof", revoked_at__isnull=True)
            .count(),
            1,
        )

    @patch("orders.services.pakbon_print_agent.log_activity")
    def test_logfout_rolt_aanmaak_terug(self, log_activity: MagicMock) -> None:
        log_activity.side_effect = RuntimeError("audit unavailable")

        with self.assertRaisesMessage(RuntimeError, "audit unavailable"):
            issue_pakbon_print_credential(tenant=self.tenant, label="bakkerij-korenschoof")

        self.assertFalse(PakbonPrintAgent.objects.for_tenant(self.tenant).exists())


class PakbonPrintCredentialLookupTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Authenticatielookup is begrensd, tenantgescoopt en volledig read-only."""

    def setUp(self) -> None:
        super().setUp()
        with patch(_TOKEN_URLSAFE, return_value=_ENTROPY_A):
            self.issued = issue_pakbon_print_credential(
                tenant=self.tenant, label="bakkerij-korenschoof"
            )

    def test_geldig_secret_binnen_eigen_tenant_geeft_agent_met_een_query(self) -> None:
        with self.assertNumQueries(1):
            agent = get_active_pakbon_print_agent(
                tenant=self.tenant, raw_secret=self.issued.raw_secret
            )

        self.assertIsNotNone(agent)
        assert agent is not None
        self.assertEqual(agent.pk, self.issued.agent.pk)

    def test_onbekend_welgevormd_secret_geeft_none(self) -> None:
        with self.assertNumQueries(1):
            agent = get_active_pakbon_print_agent(
                tenant=self.tenant, raw_secret=f"pba_{_ENTROPY_B}"
            )

        self.assertIsNone(agent)

    def test_secret_van_tenant_a_op_tenant_b_geeft_none(self) -> None:
        agent = get_active_pakbon_print_agent(
            tenant=self.other_tenant, raw_secret=self.issued.raw_secret
        )

        self.assertIsNone(agent)

    def test_ingetrokken_secret_geeft_none(self) -> None:
        self.assertTrue(
            revoke_pakbon_print_credential(tenant=self.tenant, agent_id=self.issued.agent.pk)
        )

        agent = get_active_pakbon_print_agent(tenant=self.tenant, raw_secret=self.issued.raw_secret)

        self.assertIsNone(agent)

    def test_ontbrekende_tenant_en_misvormde_secrets_doen_geen_query(self) -> None:
        malformed: list[object] = ["", None, 42, f"ovs_{_ENTROPY_A}", f"PBA_{_ENTROPY_A}"]
        malformed += ["pba_" + "A" * 42, "pba_" + "A" * 44, "pba_" + "A" * 42 + "!"]
        for raw_secret in malformed:
            with self.subTest(raw_secret=raw_secret), self.assertNumQueries(0):
                self.assertIsNone(
                    get_active_pakbon_print_agent(tenant=self.tenant, raw_secret=raw_secret)
                )

        with self.assertNumQueries(0):
            self.assertIsNone(
                get_active_pakbon_print_agent(tenant=None, raw_secret=self.issued.raw_secret)
            )

    def test_formatvalidator_accepteert_alleen_issuer_schema(self) -> None:
        self.assertTrue(is_well_formed_pakbon_print_secret(self.issued.raw_secret))
        self.assertTrue(is_well_formed_pakbon_print_secret(f"pba_{_ENTROPY_B}"))
        self.assertFalse(is_well_formed_pakbon_print_secret(f"ovs_{_ENTROPY_A}"))
        self.assertFalse(is_well_formed_pakbon_print_secret("pba_" + "A" * 42))
        self.assertFalse(is_well_formed_pakbon_print_secret(None))
        self.assertFalse(is_well_formed_pakbon_print_secret(b"pba_" + b"A" * 43))


class PakbonPrintCredentialRevokeTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Intrekken is tenantgescoopt, idempotent en schrijft een veilige auditrij."""

    def setUp(self) -> None:
        super().setUp()
        with patch(_TOKEN_URLSAFE, return_value=_ENTROPY_A):
            self.issued = issue_pakbon_print_credential(
                tenant=self.tenant, label="bakkerij-korenschoof"
            )

    def test_revoke_zet_timestamp_en_schrijft_veilige_activitylog(self) -> None:
        result = revoke_pakbon_print_credential(
            tenant=self.tenant, agent_id=self.issued.agent.pk, actor=self.user
        )

        self.assertTrue(result)
        stored = PakbonPrintAgent.objects.for_tenant(self.tenant).get(pk=self.issued.agent.pk)
        self.assertIsNotNone(stored.revoked_at)
        self.assertIn("ingetrokken", str(stored))

        entries = ActivityLog.objects.for_tenant(self.tenant).filter(
            action="pakbon_print_agent_revoked"
        )
        self.assertEqual(entries.count(), 1)
        entry = entries.get()
        serialized = json.dumps(entry.__dict__, default=str, sort_keys=True)
        self.assertEqual(entry.target_type, "pakbon_print_agent")
        self.assertEqual(entry.target_id, self.issued.agent.pk)
        self.assertEqual(entry.target_label, "bakkerij-korenschoof")
        self.assertNotIn(self.issued.raw_secret, serialized)
        self.assertNotIn(self.issued.agent.token_hash, serialized)

    def test_tweede_revoke_geeft_false_zonder_extra_log(self) -> None:
        self.assertTrue(
            revoke_pakbon_print_credential(tenant=self.tenant, agent_id=self.issued.agent.pk)
        )

        self.assertFalse(
            revoke_pakbon_print_credential(tenant=self.tenant, agent_id=self.issued.agent.pk)
        )
        self.assertEqual(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="pakbon_print_agent_revoked")
            .count(),
            1,
        )

    def test_revoke_over_tenantgrens_faalt_gesloten(self) -> None:
        result = revoke_pakbon_print_credential(
            tenant=self.other_tenant, agent_id=self.issued.agent.pk, actor=self.other_user
        )

        self.assertFalse(result)
        stored = PakbonPrintAgent.objects.for_tenant(self.tenant).get(pk=self.issued.agent.pk)
        self.assertIsNone(stored.revoked_at)
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.other_tenant)
            .filter(action="pakbon_print_agent_revoked")
            .exists()
        )

    def test_onbekend_id_en_ontbrekende_tenant_geven_false(self) -> None:
        self.assertFalse(revoke_pakbon_print_credential(tenant=self.tenant, agent_id=999999))
        with self.assertNumQueries(0):
            self.assertFalse(
                revoke_pakbon_print_credential(tenant=None, agent_id=self.issued.agent.pk)
            )

    @patch("orders.services.pakbon_print_agent.log_activity")
    def test_logfout_rolt_intrekking_terug(self, log_activity: MagicMock) -> None:
        log_activity.side_effect = RuntimeError("audit unavailable")

        with self.assertRaisesMessage(RuntimeError, "audit unavailable"):
            revoke_pakbon_print_credential(tenant=self.tenant, agent_id=self.issued.agent.pk)

        stored = PakbonPrintAgent.objects.for_tenant(self.tenant).get(pk=self.issued.agent.pk)
        self.assertIsNone(stored.revoked_at)
