"""Modeltests voor de intrekbare pakbon-print-agent-credential.

Het model bewaart uitsluitend tenant-gescoopte credentialmetadata. Uitgifte,
lookup en intrekking als handeling horen in ``orders.services.pakbon_print_agent``.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import PakbonPrintAgent


class PakbonPrintAgentModelTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Datavorm, constraints en veilige representatie van een agent."""

    HASH_A = "a" * 64
    HASH_B = "b" * 64

    def test_create_bewaart_afgesproken_metadata(self) -> None:
        agent = PakbonPrintAgent.objects.create(
            tenant=self.tenant, label="bakkerij-korenschoof", token_hash=self.HASH_A
        )

        stored = PakbonPrintAgent.objects.for_tenant(self.tenant).get(pk=agent.pk)
        self.assertEqual(stored.label, "bakkerij-korenschoof")
        self.assertEqual(stored.token_hash, self.HASH_A)
        self.assertIsNotNone(stored.created_at)
        self.assertIsNone(stored.revoked_at)

    def test_token_hash_is_platformbreed_uniek(self) -> None:
        PakbonPrintAgent.objects.create(tenant=self.tenant, label="a", token_hash=self.HASH_A)

        with self.assertRaises(IntegrityError), transaction.atomic():
            PakbonPrintAgent.objects.create(
                tenant=self.other_tenant, label="b", token_hash=self.HASH_A
            )

    def test_actief_label_is_uniek_per_tenant(self) -> None:
        PakbonPrintAgent.objects.create(
            tenant=self.tenant, label="bakkerij-korenschoof", token_hash=self.HASH_A
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            PakbonPrintAgent.objects.create(
                tenant=self.tenant, label="bakkerij-korenschoof", token_hash=self.HASH_B
            )

    def test_zelfde_label_mag_bij_andere_tenant_en_na_intrekken(self) -> None:
        PakbonPrintAgent.objects.create(
            tenant=self.tenant,
            label="bakkerij-korenschoof",
            token_hash=self.HASH_A,
            revoked_at=timezone.now(),
        )
        PakbonPrintAgent.objects.create(
            tenant=self.tenant, label="bakkerij-korenschoof", token_hash=self.HASH_B
        )
        PakbonPrintAgent.objects.create(
            tenant=self.other_tenant, label="bakkerij-korenschoof", token_hash="c" * 64
        )

        self.assertEqual(PakbonPrintAgent.objects.for_tenant(self.tenant).count(), 2)
        self.assertEqual(PakbonPrintAgent.objects.for_tenant(self.other_tenant).count(), 1)

    def test_for_tenant_isoleert_agents(self) -> None:
        mine = PakbonPrintAgent.objects.create(
            tenant=self.tenant, label="mijn", token_hash=self.HASH_A
        )
        PakbonPrintAgent.objects.create(
            tenant=self.other_tenant, label="ander", token_hash=self.HASH_B
        )

        self.assertQuerySetEqual(
            PakbonPrintAgent.objects.for_tenant(self.tenant), [mine], ordered=False
        )
        with self.assertRaises(PakbonPrintAgent.DoesNotExist):
            PakbonPrintAgent.objects.for_tenant(self.other_tenant).get(pk=mine.pk)

    def test_str_en_repr_lekken_geen_hash_en_tonen_status(self) -> None:
        agent = PakbonPrintAgent.objects.create(
            tenant=self.tenant, label="bakkerij-korenschoof", token_hash=self.HASH_A
        )

        self.assertNotIn(self.HASH_A, str(agent))
        self.assertNotIn(self.HASH_A, repr(agent))
        self.assertIn("actief", str(agent))
        self.assertIn("state=active", repr(agent))

        agent.revoked_at = timezone.now()
        self.assertIn("ingetrokken", str(agent))
        self.assertIn("state=revoked", repr(agent))
