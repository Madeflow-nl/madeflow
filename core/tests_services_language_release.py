"""Talenpakket atomair en controleerbaar vrijgeven of intrekken (COMMIT_95)."""

from __future__ import annotations

import tempfile
from datetime import date
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command

from core.language_policy import (
    LANGUAGE_PACK_ALL,
    LANGUAGE_PACK_NL,
    allowed_languages,
    require_supported_language,
)
from core.models import ActivityLog, Tenant
from core.services.language_readiness import ReadinessGap, ReadinessReport
from core.services.language_release import (
    LanguageReleaseError,
    evidence_checksum,
    release_language_pack,
    withdraw_language_pack,
)
from core.test_base import TwoTenantTestCase
from orders.models import Order

READINESS = "core.services.language_release.check_language_readiness"


def report(*gaps: ReadinessGap) -> ReadinessReport:
    return ReadinessReport(tenant="t", release_version="2.140.0", gaps=gaps)


class LanguageReleaseTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.platform = User.objects.create_superuser(
            "platform", password="x-wachtwoord-1"
        )  # noqa: S106
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.evidence = Path(folder.name) / "bewijs.json"
        self.evidence.write_text('{"release_version": "2.140.0"}', encoding="utf-8")
        self.dekking = Path(folder.name) / "dekking_rijen.json"
        self.dekking.write_text('{"rijen": ["K01"]}', encoding="utf-8")

    def release(self, **changes: Any) -> Any:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "actor": self.platform,
            "release_version": "2.140.0",
            "evidence_path": self.evidence,
            "dekking": self.dekking,
            "catalog_check": lambda: None,
        }
        values.update(changes)
        return release_language_pack(**values)

    def pack(self) -> str:
        return str(Tenant.objects.get(pk=self.tenant.pk).language_pack)

    def test_dry_run_is_default_and_writes_nothing(self) -> None:
        with patch(READINESS, return_value=report()):
            result = self.release()
        self.assertFalse(result.applied)
        self.assertEqual(result.checksum, evidence_checksum(self.evidence))
        self.assertEqual(self.pack(), LANGUAGE_PACK_NL)
        self.assertFalse(ActivityLog.objects.filter(action="talenpakket_vrijgegeven").exists())

    def test_apply_switches_all_three_at_once_with_audit(self) -> None:
        checksum = evidence_checksum(self.evidence)
        with patch(READINESS, return_value=report()):
            result = self.release(apply=True, checksum=checksum)
        self.assertTrue(result.applied)
        self.tenant.refresh_from_db()
        self.assertEqual(allowed_languages(self.tenant), ("nl", "en", "de", "fr"))
        log = ActivityLog.objects.get(action="talenpakket_vrijgegeven")
        self.assertEqual((log.tenant_id, log.actor_id), (self.tenant.pk, self.platform.pk))
        self.assertEqual(log.changes["evidence_checksum"], checksum)
        self.assertEqual(
            Tenant.objects.get(pk=self.other_tenant.pk).language_pack, LANGUAGE_PACK_NL
        )
        with patch(READINESS, return_value=report()):
            again = self.release(apply=True, checksum=checksum)
        self.assertFalse(again.applied)

    def test_stale_or_changed_evidence_and_not_ready_refuse_without_writes(self) -> None:
        checksum = evidence_checksum(self.evidence)
        cases = {
            "checksum_mismatch": ({"checksum": "0" * 64}, report()),
            "not_ready": ({"checksum": checksum}, report(ReadinessGap("review_missing", "fr"))),
        }
        for code, (changes, outcome) in cases.items():
            with self.subTest(code=code), patch(READINESS, return_value=outcome):
                with self.assertRaises(LanguageReleaseError) as caught:
                    self.release(apply=True, **changes)
                self.assertEqual(caught.exception.code, code)

        # Manifest wijzigt tussen het tonen van de checksum en de hercontrole onder de lock.
        def wijzig_tijdens_lock(**kwargs: Any) -> ReadinessReport:
            return report()

        original = evidence_checksum
        calls = iter([checksum, "f" * 64])
        with (
            patch(READINESS, side_effect=wijzig_tijdens_lock),
            patch(
                "core.services.language_release.evidence_checksum",
                side_effect=lambda path: next(calls, original(path)),
            ),
        ):
            with self.assertRaises(LanguageReleaseError) as caught:
                self.release(apply=True, checksum=checksum)
        self.assertEqual(caught.exception.code, "evidence_changed")
        self.assertEqual(self.pack(), LANGUAGE_PACK_NL)
        self.assertFalse(ActivityLog.objects.filter(action="talenpakket_vrijgegeven").exists())

    def test_only_an_active_superuser_may_release_or_withdraw(self) -> None:
        owner = self.user
        inactive = User.objects.create_superuser("oud", password="x-wachtwoord-2")  # noqa: S106
        User.objects.filter(pk=inactive.pk).update(is_active=False)
        inactive.refresh_from_db()
        for actor in (None, owner, inactive):
            with self.subTest(actor=actor), self.assertRaises(LanguageReleaseError):
                self.release(actor=actor)
            with self.subTest(actor=actor), self.assertRaises(LanguageReleaseError):
                withdraw_language_pack(tenant=self.tenant, actor=actor, reason="test")

    def test_withdraw_stops_new_choices_but_history_keeps_its_language(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(language_pack=LANGUAGE_PACK_ALL)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            language="fr",
            total=0,
            order_date=date(2026, 11, 9),
        )
        with self.assertRaises(LanguageReleaseError):
            withdraw_language_pack(tenant=self.tenant, actor=self.platform, reason=" ")
        self.assertTrue(
            withdraw_language_pack(tenant=self.tenant, actor=self.platform, reason="taalfout")
        )
        self.tenant.refresh_from_db()
        self.assertEqual(allowed_languages(self.tenant), ("nl",))
        order.refresh_from_db()
        self.assertEqual(require_supported_language(order.language), "fr")
        self.assertTrue(ActivityLog.objects.filter(action="talenpakket_ingetrokken").exists())
        self.assertFalse(
            withdraw_language_pack(tenant=self.tenant, actor=self.platform, reason="x")
        )

    def test_command_dry_run_reports_checksum_and_real_check_refuses_today(self) -> None:
        # De catalogus-check (makemessages over de hele code, ~30 s) draait één keer echt;
        # beide aanroepen hieronder krijgen die uitkomst in plaats van alles twee keer te scannen.
        from core.management.commands import release_languages

        catalogus = release_languages._catalog_check()
        out = StringIO()
        with patch.object(release_languages, "_catalog_check", return_value=catalogus):
            call_command(
                "release_languages",
                "--tenant", self.tenant.slug, "--actor", "platform",
                "--release-version", "2.140.0", "--evidence", str(self.evidence),
                stdout=out,
            )  # fmt: skip
            text = out.getvalue()
            self.assertIn(f"checksum={evidence_checksum(self.evidence)}", text)
            self.assertIn("NIET GEREED", text)
            self.assertIn("applied=False language_pack=nl", text)
            with self.assertRaises(CommandError) as caught:
                call_command(
                    "release_languages",
                    "--tenant", self.tenant.slug, "--actor", "platform",
                    "--release-version", "2.140.0", "--evidence", str(self.evidence),
                    "--apply", "--checksum", evidence_checksum(self.evidence),
                    stdout=StringIO(),
                )  # fmt: skip
        self.assertIn("not_ready", str(caught.exception))
        self.assertEqual(self.pack(), LANGUAGE_PACK_NL)
