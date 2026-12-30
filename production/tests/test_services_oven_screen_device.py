"""Tests voor uitgifte, lookup en intrekking van oven-screencredentials."""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock, patch

from core.models import ActivityLog
from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from production.models import OvenScreenDevice
from production.services.oven_screen_device import (
    get_active_oven_screen_device,
    hash_oven_screen_secret,
    is_well_formed_oven_screen_secret,
    issue_oven_screen_credential,
    revoke_oven_screen_credential,
)

_ENTROPY_A = "A" * 43
_ENTROPY_B = "B" * 43


class OvenScreenCredentialIssueTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Uitgifte toont het hoge-entropiesecret eenmaal en logt alleen metadata."""

    @patch("production.services.oven_screen_device.secrets.token_urlsafe")
    def test_issue_vraagt_32_random_bytes_en_retourneert_raw_eenmaal(
        self, token_urlsafe: MagicMock
    ) -> None:
        token_urlsafe.return_value = _ENTROPY_A

        issued = issue_oven_screen_credential(
            tenant=self.tenant,
            label="  Oven links  ",
            actor=self.user,
        )

        token_urlsafe.assert_called_once_with(32)
        self.assertEqual(issued.raw_secret, f"ovs_{_ENTROPY_A}")
        self.assertEqual(issued.device.label, "Oven links")

    def test_twee_uitgiftes_hebben_verschillende_256_bit_secrets(self) -> None:
        first = issue_oven_screen_credential(tenant=self.tenant, label="Oven links")
        second = issue_oven_screen_credential(tenant=self.tenant, label="Oven rechts")

        self.assertNotEqual(first.raw_secret, second.raw_secret)
        self.assertRegex(first.raw_secret, re.compile(r"^ovs_[A-Za-z0-9_-]{43}$"))
        self.assertRegex(second.raw_secret, re.compile(r"^ovs_[A-Za-z0-9_-]{43}$"))

    @patch("production.services.oven_screen_device.secrets.token_urlsafe")
    def test_database_bewaart_alleen_sha256_hash(self, token_urlsafe: MagicMock) -> None:
        token_urlsafe.return_value = _ENTROPY_A
        issued = issue_oven_screen_credential(tenant=self.tenant, label="Oven links")

        stored = OvenScreenDevice.objects.for_tenant(self.tenant).get(pk=issued.device.pk)

        self.assertEqual(stored.token_hash, hash_oven_screen_secret(issued.raw_secret))
        self.assertEqual(len(stored.token_hash), 64)
        self.assertNotEqual(stored.token_hash, issued.raw_secret)

    @patch("production.services.oven_screen_device.secrets.token_urlsafe")
    def test_returnobject_repr_lekt_secret_of_hash_niet(self, token_urlsafe: MagicMock) -> None:
        token_urlsafe.return_value = _ENTROPY_A
        issued = issue_oven_screen_credential(tenant=self.tenant, label="Oven links")

        rendered = repr(issued)

        self.assertNotIn(issued.raw_secret, rendered)
        self.assertNotIn(issued.device.token_hash, rendered)
        self.assertIn("Oven links", rendered)

    @patch("production.services.oven_screen_device.secrets.token_urlsafe")
    def test_activitylog_bevat_geen_secret_of_hash(self, token_urlsafe: MagicMock) -> None:
        token_urlsafe.return_value = _ENTROPY_A
        issued = issue_oven_screen_credential(
            tenant=self.tenant,
            label="Oven links",
            actor=self.user,
        )

        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="oven_screen_device_created")
        serialized = json.dumps(entry.__dict__, default=str, sort_keys=True)

        self.assertEqual(entry.target_type, "oven_screen_device")
        self.assertEqual(entry.target_id, issued.device.pk)
        self.assertEqual(entry.target_label, "Oven links")
        self.assertNotIn(issued.raw_secret, serialized)
        self.assertNotIn(issued.device.token_hash, serialized)

    def test_leeg_label_faalt_zonder_write(self) -> None:
        with self.assertRaisesMessage(ValueError, "Een oven-screenlabel is verplicht."):
            issue_oven_screen_credential(tenant=self.tenant, label="   ")

        self.assertFalse(OvenScreenDevice.objects.for_tenant(self.tenant).exists())
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="oven_screen_device_created")
            .exists()
        )

    @patch("production.services.oven_screen_device.log_activity")
    def test_logfout_rolt_devicecreate_terug(self, log_activity: MagicMock) -> None:
        log_activity.side_effect = RuntimeError("audit unavailable")

        with self.assertRaisesMessage(RuntimeError, "audit unavailable"):
            issue_oven_screen_credential(tenant=self.tenant, label="Oven links")

        self.assertFalse(OvenScreenDevice.objects.for_tenant(self.tenant).exists())


class OvenScreenCredentialLookupTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Authenticatielookup is begrensd, tenantgescope en volledig read-only."""

    def setUp(self) -> None:
        super().setUp()
        with patch(
            "production.services.oven_screen_device.secrets.token_urlsafe",
            return_value=_ENTROPY_A,
        ):
            self.issued = issue_oven_screen_credential(
                tenant=self.tenant,
                label="Oven links",
            )

    def test_geldige_lookup_gebruikt_exact_een_query(self) -> None:
        activity_count = ActivityLog.objects.for_tenant(self.tenant).count()

        with self.assertNumQueries(1):
            found = get_active_oven_screen_device(
                tenant=self.tenant,
                raw_secret=self.issued.raw_secret,
            )

        self.assertEqual(found, self.issued.device)
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), activity_count)

    def test_onbekend_welgevormd_secret_geeft_none_met_een_query(self) -> None:
        unknown = f"ovs_{_ENTROPY_B}"

        with self.assertNumQueries(1):
            found = get_active_oven_screen_device(tenant=self.tenant, raw_secret=unknown)

        self.assertIsNone(found)

    def test_cross_tenant_secret_geeft_none(self) -> None:
        with self.assertNumQueries(1):
            found = get_active_oven_screen_device(
                tenant=self.other_tenant,
                raw_secret=self.issued.raw_secret,
            )

        self.assertIsNone(found)

    def test_ingetrokken_secret_geeft_none(self) -> None:
        self.assertTrue(
            revoke_oven_screen_credential(
                tenant=self.tenant,
                device_id=self.issued.device.pk,
            )
        )

        with self.assertNumQueries(1):
            found = get_active_oven_screen_device(
                tenant=self.tenant,
                raw_secret=self.issued.raw_secret,
            )

        self.assertIsNone(found)

    def test_ontbrekende_tenant_en_malformed_secrets_doen_geen_query(self) -> None:
        malformed: tuple[object, ...] = (
            "",
            " ",
            None,
            123,
            _ENTROPY_A,
            f"Bearer {_ENTROPY_A}",
            "ovs_te-kort",
            f"ovs_{'!' * 43}",
        )

        for raw_secret in malformed:
            with self.subTest(raw_secret=raw_secret), self.assertNumQueries(0):
                self.assertIsNone(
                    get_active_oven_screen_device(
                        tenant=self.tenant,
                        raw_secret=raw_secret,
                    )
                )

        with self.assertNumQueries(0):
            self.assertIsNone(
                get_active_oven_screen_device(
                    tenant=None,
                    raw_secret=self.issued.raw_secret,
                )
            )

    def test_formatvalidator_accepteert_alleen_issuer_schema(self) -> None:
        self.assertTrue(is_well_formed_oven_screen_secret(self.issued.raw_secret))
        self.assertFalse(is_well_formed_oven_screen_secret(self.issued.raw_secret + "x"))
        self.assertFalse(
            is_well_formed_oven_screen_secret(self.issued.raw_secret.removeprefix("ovs_"))
        )


class OvenScreenCredentialRevokeTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    """Intrekken raakt exact één tenantdevice en is atomisch auditbaar."""

    def setUp(self) -> None:
        super().setUp()
        with patch(
            "production.services.oven_screen_device.secrets.token_urlsafe",
            return_value=_ENTROPY_A,
        ):
            self.issued = issue_oven_screen_credential(
                tenant=self.tenant,
                label="Oven links",
                actor=self.user,
            )

    def test_revoke_zet_timestamp_en_schrijft_veilige_activitylog(self) -> None:
        revoked = revoke_oven_screen_credential(
            tenant=self.tenant,
            device_id=self.issued.device.pk,
            actor=self.user,
        )

        self.assertTrue(revoked)
        self.issued.device.refresh_from_db()
        self.assertIsNotNone(self.issued.device.revoked_at)
        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="oven_screen_device_revoked")
        serialized = json.dumps(entry.__dict__, default=str, sort_keys=True)
        self.assertEqual(entry.target_id, self.issued.device.pk)
        self.assertEqual(entry.target_label, "Oven links")
        self.assertNotIn(self.issued.raw_secret, serialized)
        self.assertNotIn(self.issued.device.token_hash, serialized)

    def test_cross_tenant_revoke_faalt_gesloten(self) -> None:
        activity_count = ActivityLog.objects.count()

        revoked = revoke_oven_screen_credential(
            tenant=self.other_tenant,
            device_id=self.issued.device.pk,
            actor=self.other_user,
        )

        self.assertFalse(revoked)
        self.issued.device.refresh_from_db()
        self.assertIsNone(self.issued.device.revoked_at)
        self.assertEqual(ActivityLog.objects.count(), activity_count)

    def test_onbekend_of_al_ingetrokken_device_is_idempotent(self) -> None:
        self.assertFalse(revoke_oven_screen_credential(tenant=self.tenant, device_id=999_999))
        self.assertTrue(
            revoke_oven_screen_credential(
                tenant=self.tenant,
                device_id=self.issued.device.pk,
            )
        )
        log_count = ActivityLog.objects.for_tenant(self.tenant).count()

        self.assertFalse(
            revoke_oven_screen_credential(
                tenant=self.tenant,
                device_id=self.issued.device.pk,
            )
        )
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), log_count)

    def test_ontbrekende_tenant_faalt_zonder_query(self) -> None:
        with self.assertNumQueries(0):
            revoked = revoke_oven_screen_credential(
                tenant=None,
                device_id=self.issued.device.pk,
            )

        self.assertFalse(revoked)

    @patch("production.services.oven_screen_device.log_activity")
    def test_logfout_rolt_revocation_terug(self, log_activity: MagicMock) -> None:
        log_activity.side_effect = RuntimeError("audit unavailable")

        with self.assertRaisesMessage(RuntimeError, "audit unavailable"):
            revoke_oven_screen_credential(
                tenant=self.tenant,
                device_id=self.issued.device.pk,
            )

        self.issued.device.refresh_from_db()
        self.assertIsNone(self.issued.device.revoked_at)
