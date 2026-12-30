"""Modeltests voor de intrekbare oven-screencredential.

Het model bewaart uitsluitend tenantgescope credentialmetadata. Authenticatie,
uitgifte en intrekking als handeling horen in de service van COMMIT_7.
"""

from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from production.models import OvenScreenDevice


class OvenScreenDeviceModelTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Datavorm, constraints en veilige representatie van een device."""

    HASH_A = "a" * 64
    HASH_B = "b" * 64

    def _create_device(
        self,
        *,
        token_hash: str = HASH_A,
        label: str = "Oven links",
    ) -> OvenScreenDevice:
        return OvenScreenDevice.objects.create(
            tenant=self.tenant,
            label=label,
            token_hash=token_hash,
        )

    def test_create_bewaart_afgesproken_metadata(self) -> None:
        device = self._create_device()

        self.assertEqual(device.tenant, self.tenant)
        self.assertEqual(device.label, "Oven links")
        self.assertEqual(device.token_hash, self.HASH_A)
        self.assertIsNotNone(device.created_at)
        self.assertIsNone(device.revoked_at)

    def test_model_heeft_alleen_afgesproken_concrete_velden(self) -> None:
        field_names = {field.name for field in OvenScreenDevice._meta.concrete_fields}

        self.assertEqual(
            field_names,
            {"id", "tenant", "label", "token_hash", "created_at", "revoked_at"},
        )

    def test_created_at_wordt_automatisch_gevuld(self) -> None:
        before = timezone.now()
        device = self._create_device()
        after = timezone.now()

        self.assertLessEqual(before, device.created_at)
        self.assertLessEqual(device.created_at, after)

    def test_token_hash_is_platformbreed_uniek(self) -> None:
        self._create_device()

        with self.assertRaises(IntegrityError), transaction.atomic():
            OvenScreenDevice.objects.create(
                tenant=self.other_tenant,
                label="Oven rechts",
                token_hash=self.HASH_A,
            )

    def test_verschillende_hashes_zijn_toegestaan(self) -> None:
        first = self._create_device()
        second = self._create_device(token_hash=self.HASH_B, label="Oven rechts")

        self.assertNotEqual(first.token_hash, second.token_hash)
        self.assertEqual(OvenScreenDevice.objects.for_tenant(self.tenant).count(), 2)

    def test_for_tenant_isoleert_devices(self) -> None:
        own = self._create_device()
        foreign = OvenScreenDevice.objects.create(
            tenant=self.other_tenant,
            label="Oven andere bakker",
            token_hash=self.HASH_B,
        )

        own_ids = set(OvenScreenDevice.objects.for_tenant(self.tenant).values_list("id", flat=True))
        foreign_ids = set(
            OvenScreenDevice.objects.for_tenant(self.other_tenant).values_list("id", flat=True)
        )

        self.assertEqual(own_ids, {own.id})
        self.assertEqual(foreign_ids, {foreign.id})

    def test_cross_tenant_get_faalt_gesloten(self) -> None:
        foreign = OvenScreenDevice.objects.create(
            tenant=self.other_tenant,
            label="Oven andere bakker",
            token_hash=self.HASH_B,
        )

        with self.assertRaises(OvenScreenDevice.DoesNotExist):
            OvenScreenDevice.objects.for_tenant(self.tenant).get(pk=foreign.pk)

    def test_revoked_at_bewaart_device_voor_audit(self) -> None:
        device = self._create_device()
        revoked_at = timezone.now() - timedelta(seconds=1)

        device.revoked_at = revoked_at
        device.save(update_fields=["revoked_at"])

        stored = OvenScreenDevice.objects.for_tenant(self.tenant).get(pk=device.pk)
        self.assertEqual(stored.revoked_at, revoked_at)
        self.assertEqual(OvenScreenDevice.objects.for_tenant(self.tenant).count(), 1)

    def test_stringrepresentatie_lekt_geen_hash(self) -> None:
        device = self._create_device()

        rendered = str(device)

        self.assertEqual(rendered, "OvenScreenDevice Oven links (actief)")
        self.assertNotIn(self.HASH_A, rendered)

    def test_repr_lekt_geen_hash(self) -> None:
        device = self._create_device()

        rendered = repr(device)

        self.assertIn("OvenScreenDevice", rendered)
        self.assertIn("Oven links", rendered)
        self.assertNotIn(self.HASH_A, rendered)

    def test_ingetrokken_status_is_veilig_zichtbaar(self) -> None:
        device = self._create_device()
        device.revoked_at = timezone.now()

        self.assertEqual(str(device), "OvenScreenDevice Oven links (ingetrokken)")
        self.assertIn("state=revoked", repr(device))
        self.assertNotIn(self.HASH_A, repr(device))
