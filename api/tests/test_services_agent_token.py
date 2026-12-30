"""Uitgeven, vinden en intrekken van agent-sleutels (ADR-0018, D1, D3, D11, D12)."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.utils import timezone

from api.models import AgentScope, AgentToken
from api.services.agent_token import (
    geef_uit,
    hash_geheim,
    is_actieve_owner,
    is_goed_gevormd,
    trek_in,
    vind,
)
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

LEZEN = [AgentScope.BESTELLINGEN_LEZEN.value]


class AgentTokenServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()

    def _geef_uit(self, **kwargs: object) -> tuple[AgentToken, str]:
        velden: dict[str, object] = {
            "tenant": self.tenant,
            "door": self.user,
            "label": "Claude op laptop",
            "scopes": LEZEN,
            "dagen": 30,
        }
        velden.update(kwargs)
        with self.captureOnCommitCallbacks(execute=True):
            uit = geef_uit(**velden)  # type: ignore[arg-type]
        return uit.token, uit.geheim

    def test_geheim_heeft_prefix_en_alleen_de_hash_staat_in_de_database(self) -> None:
        token, geheim = self._geef_uit()
        self.assertTrue(geheim.startswith("mfa_"))
        self.assertGreaterEqual(len(geheim), 47)
        token.refresh_from_db()
        self.assertEqual(token.token_hash, hash_geheim(geheim))
        self.assertNotIn(geheim, str(AgentToken.objects.filter(pk=token.pk).values().first()))

    def test_niet_owner_kan_geen_sleutel_maken(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_EMPLOYEE)
        with self.assertRaises(PermissionError):
            self._geef_uit()

    def test_overrulen_zonder_regels_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            self._geef_uit(scopes=[AgentScope.CAPACITEIT_OVERRULEN.value])

    def test_andere_looptijd_dan_30_60_90_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            self._geef_uit(dagen=365)

    def test_vind_alleen_binnen_eigen_tenant_en_bruikbaar(self) -> None:
        token, geheim = self._geef_uit()
        self.assertEqual(vind(tenant=self.tenant, geheim=geheim), token)
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        self.assertIsNone(vind(tenant=ander, geheim=geheim))
        self.assertIsNone(vind(tenant=None, geheim=geheim))
        self.assertIsNone(vind(tenant=self.tenant, geheim="mfa_kapot"))
        later = timezone.now() + timedelta(days=31)
        self.assertIsNone(vind(tenant=self.tenant, geheim=geheim, nu=later))

    def test_maker_zonder_owner_rol_maakt_de_sleutel_dood(self) -> None:
        _token, geheim = self._geef_uit()
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertIsNone(vind(tenant=self.tenant, geheim=geheim))

    def test_intrekken_werkt_direct_en_is_eenmalig(self) -> None:
        token, geheim = self._geef_uit()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(trek_in(tenant=self.tenant, token_id=token.pk, door=self.user))
        self.assertIsNone(vind(tenant=self.tenant, geheim=geheim))
        self.assertFalse(trek_in(tenant=self.tenant, token_id=token.pk, door=self.user))

    def test_eigenaren_krijgen_mail_zonder_geheim(self) -> None:
        tweede = User.objects.create_user("tweede", "tweede@voorbeeld.test", "x")
        TenantStaff.objects.create(
            user=tweede, tenant=self.tenant, role=TenantStaff.ROLE_OWNER, is_active=True
        )
        mail.outbox.clear()
        token, geheim = self._geef_uit()
        ontvangers = sorted(m.to[0] for m in mail.outbox)
        self.assertEqual(ontvangers, ["eigenaar@voorbeeld.test", "tweede@voorbeeld.test"])
        for bericht in mail.outbox:
            self.assertNotIn(geheim, f"{bericht.subject} {bericht.body}")
            self.assertNotIn(token.token_hash, bericht.body)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            trek_in(tenant=self.tenant, token_id=token.pk, door=self.user)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("ingetrokken", mail.outbox[0].subject)


class AgentTokenHulpfunctieTests(MadeFlowTestCase):
    def test_hash_geheim_is_vaste_sha256(self) -> None:
        self.assertEqual(len(hash_geheim("mfa_x")), 64)
        self.assertEqual(hash_geheim("mfa_x"), hash_geheim("mfa_x"))

    def test_is_goed_gevormd_alleen_exact_schema(self) -> None:
        self.assertTrue(is_goed_gevormd("mfa_" + "a" * 43))
        self.assertFalse(is_goed_gevormd("pba_" + "a" * 43))
        self.assertFalse(is_goed_gevormd("mfa_" + "a" * 42))
        self.assertFalse(is_goed_gevormd(None))

    def test_is_actieve_owner_volgt_rol_en_actief(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.assertTrue(is_actieve_owner(self.user, self.tenant))
        TenantStaff.objects.filter(user=self.user).update(is_active=False)
        self.assertFalse(is_actieve_owner(self.user, self.tenant))
        self.assertFalse(is_actieve_owner(None, self.tenant))


class AgentIngangSchakelaarTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )

    def test_owner_zet_de_vlag_aan_en_uit(self) -> None:
        from api.services.agent_token import zet_ingang

        self.assertTrue(zet_ingang(tenant=self.tenant, aan=True, door=self.user))
        self.assertTrue(self.tenant.agent_api_actief)
        self.assertFalse(zet_ingang(tenant=self.tenant, aan=True, door=self.user))
        self.assertTrue(zet_ingang(tenant=self.tenant, aan=False, door=self.user))

    def test_niet_owner_mag_niet(self) -> None:
        from api.services.agent_token import zet_ingang

        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        with self.assertRaises(PermissionError):
            zet_ingang(tenant=self.tenant, aan=True, door=self.user)
