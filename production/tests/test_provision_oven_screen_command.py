"""Operatorcontract voor het oven-screenprovisioningcommando."""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import ActivityLog
from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from production.models import OvenScreenDevice
from production.services.oven_screen_device import issue_oven_screen_credential

_RAW_SECRET = "ovs_" + "A" * 43


class ProvisionOvenScreenCommandTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    def _call(self, *args: str) -> tuple[str, str]:
        stdout = StringIO()
        stderr = StringIO()
        call_command("provision_oven_screen", *args, stdout=stdout, stderr=stderr)
        return stdout.getvalue(), stderr.getvalue()

    @patch(
        "production.services.oven_screen_device.secrets.token_urlsafe",
        return_value="A" * 43,
    )
    def test_issue_toont_secret_precies_eenmaal_en_bewaart_alleen_hash(
        self,
        _token_urlsafe: object,
    ) -> None:
        stdout, stderr = self._call(
            "issue",
            "--tenant",
            self.tenant.slug,
            "--label",
            "  Oven links  ",
        )

        device = OvenScreenDevice.objects.for_tenant(self.tenant).get()
        self.assertEqual(device.label, "Oven links")
        self.assertEqual(stdout.count(_RAW_SECRET), 1)
        self.assertIn(f"device-id={device.pk}", stdout)
        self.assertNotIn(device.token_hash, stdout)
        self.assertNotIn(_RAW_SECRET, stderr)
        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="oven_screen_device_created")
        self.assertEqual(entry.target_id, device.pk)
        self.assertIsNone(entry.actor)

    @patch(
        "production.services.oven_screen_device.secrets.token_urlsafe",
        return_value="A" * 43,
    )
    def test_secret_verschijnt_niet_in_activitylogger(
        self,
        _token_urlsafe: object,
    ) -> None:
        with patch("core.services.activity_log.logger.info") as log_info:
            stdout, stderr = self._call(
                "issue",
                "--tenant",
                self.tenant.slug,
                "--label",
                "Oven links",
            )

        rendered_log = repr(log_info.call_args_list)
        self.assertEqual(stdout.count(_RAW_SECRET), 1)
        self.assertNotIn(_RAW_SECRET, rendered_log)
        self.assertNotIn(_RAW_SECRET, stderr)

    def test_onbekende_tenant_verandert_niets(self) -> None:
        for action in ("issue", "revoke"):
            args = (
                (action, "--tenant", "bestaat-niet", "--label", "Oven")
                if action == "issue"
                else (action, "--tenant", "bestaat-niet", "--device-id", "1", "--confirm")
            )
            with self.subTest(action=action), self.assertRaises(CommandError):
                self._call(*args)

        self.assertFalse(OvenScreenDevice.objects.exists())
        self.assertFalse(
            ActivityLog.objects.filter(
                action__in=("oven_screen_device_created", "oven_screen_device_revoked")
            ).exists()
        )

    def test_dubbel_actief_label_faalt_zonder_tweede_device(self) -> None:
        issue_oven_screen_credential(tenant=self.tenant, label="Oven links")
        log_count = ActivityLog.objects.count()

        with self.assertRaisesMessage(CommandError, "Er bestaat al een actief"):
            self._call(
                "issue",
                "--tenant",
                self.tenant.slug,
                "--label",
                "oven LINKS",
            )

        self.assertEqual(OvenScreenDevice.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(ActivityLog.objects.count(), log_count)

    def test_revoke_vergt_confirm_en_intrekt_exact_tenantdevice(self) -> None:
        issued = issue_oven_screen_credential(tenant=self.tenant, label="Oven links")

        with self.assertRaisesMessage(CommandError, "vereist --confirm"):
            self._call(
                "revoke",
                "--tenant",
                self.tenant.slug,
                "--device-id",
                str(issued.device.pk),
            )
        issued.device.refresh_from_db()
        self.assertIsNone(issued.device.revoked_at)

        stdout, stderr = self._call(
            "revoke",
            "--tenant",
            self.tenant.slug,
            "--device-id",
            str(issued.device.pk),
            "--confirm",
        )

        issued.device.refresh_from_db()
        self.assertIsNotNone(issued.device.revoked_at)
        self.assertIn(f"device-id={issued.device.pk}", stdout)
        self.assertNotIn(issued.raw_secret, stdout + stderr)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="oven_screen_device_revoked", target_id=issued.device.pk)
            .exists()
        )

    def test_cross_tenant_en_onbekend_device_falen_gelijk_zonder_write(self) -> None:
        issued = issue_oven_screen_credential(tenant=self.tenant, label="Oven links")
        log_count = ActivityLog.objects.count()
        messages = []
        for device_id in (issued.device.pk, 999_999):
            with self.assertRaises(CommandError) as caught:
                self._call(
                    "revoke",
                    "--tenant",
                    self.other_tenant.slug,
                    "--device-id",
                    str(device_id),
                    "--confirm",
                )
            messages.append(str(caught.exception))

        self.assertEqual(messages[0], messages[1])
        issued.device.refresh_from_db()
        self.assertIsNone(issued.device.revoked_at)
        self.assertEqual(ActivityLog.objects.count(), log_count)

    def test_ongeldig_label_en_device_id_falen_zonder_write(self) -> None:
        for args in (
            ("issue", "--tenant", self.tenant.slug, "--label", "   "),
            ("issue", "--tenant", self.tenant.slug, "--label", "x" * 121),
            (
                "revoke",
                "--tenant",
                self.tenant.slug,
                "--device-id",
                "0",
                "--confirm",
            ),
        ):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self._call(*args)
        self.assertFalse(OvenScreenDevice.objects.exists())

    def test_geen_actie_of_verplichte_optie_faalt_zonder_write(self) -> None:
        for args in ((), ("issue", "--tenant", self.tenant.slug)):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self._call(*args)
        self.assertFalse(OvenScreenDevice.objects.exists())
