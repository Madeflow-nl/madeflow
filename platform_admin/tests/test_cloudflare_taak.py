"""De Cloudflare-routes lopen via de beheer-worker (hardening 11 dec 2026)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase

from platform_admin.cloudflare import CloudflareResult
from platform_admin.tasks import (
    QUEUE,
    cloudflare_routes_taak,
    routes_uitkomst,
    slug_is_geldig,
    vraag_routes_aan,
)


def _u(slug: str) -> dict[str, Any]:
    uitkomst = routes_uitkomst(slug)
    assert uitkomst is not None
    return uitkomst


class SlugTests(SimpleTestCase):
    def test_geldige_slugs(self) -> None:
        for slug in ("hlw", "bakkerij-de-eik", "a1", "x"):
            with self.subTest(slug=slug):
                self.assertTrue(slug_is_geldig(slug))

    def test_ongeldige_slugs(self) -> None:
        for slug in ("", "-a", "a-", "A", "a.b", "a/b", "a_b", "evil.com#", "a" * 60, "a b"):
            with self.subTest(slug=slug):
                self.assertFalse(slug_is_geldig(slug))


class TaakTests(TestCase):
    @patch("platform_admin.tasks._bakkerij_bestaat", return_value=True)
    @patch("platform_admin.cloudflare.add_staging_routes")
    def test_toevoegen(self, add: MagicMock, _bestaat: MagicMock) -> None:
        add.return_value = CloudflareResult(success=True, message="ok", routes_added=["x"])
        self.assertEqual(cloudflare_routes_taak("toevoegen", "nieuw"), "ok")
        add.assert_called_once_with("nieuw")
        self.assertEqual(_u("nieuw")["status"], "ok")

    @patch("platform_admin.tasks._bakkerij_bestaat", return_value=False)
    @patch("platform_admin.cloudflare.remove_staging_routes")
    def test_verwijderen(self, remove: MagicMock, _bestaat: MagicMock) -> None:
        remove.return_value = CloudflareResult(success=True, message="weg", routes_removed=["x"])
        self.assertEqual(cloudflare_routes_taak("verwijderen", "oud"), "weg")
        remove.assert_called_once_with("oud")

    @patch("platform_admin.cloudflare.add_staging_routes")
    @patch("platform_admin.cloudflare.remove_staging_routes")
    def test_weigert_onbekende_actie_en_rare_slug(self, remove: MagicMock, add: MagicMock) -> None:
        self.assertIn("geweigerd", cloudflare_routes_taak("vervangen", "nieuw"))
        self.assertIn("geweigerd", cloudflare_routes_taak("toevoegen", "evil.example.com"))
        add.assert_not_called()
        remove.assert_not_called()


class DatabaseToetsTests(TestCase):
    """Koude blik 622a82a62 (middel 2): via de broker geen live route weghalen."""

    def setUp(self) -> None:
        from core.models import Tenant

        Tenant.objects.create(name="Live Bakker", slug="live-bakker")

    @patch("platform_admin.cloudflare.remove_staging_routes")
    def test_verwijderen_van_bestaande_bakkerij_geweigerd(self, remove: MagicMock) -> None:
        with self.assertLogs("platform_admin.tasks", level="ERROR"):
            uit = cloudflare_routes_taak("verwijderen", "live-bakker")
        self.assertIn("geweigerd", uit)
        remove.assert_not_called()
        self.assertEqual(_u("live-bakker")["status"], "geweigerd")

    @patch("platform_admin.cloudflare.add_staging_routes")
    def test_toevoegen_voor_onbekende_bakkerij_geweigerd(self, add: MagicMock) -> None:
        with self.assertLogs("platform_admin.tasks", level="ERROR"):
            uit = cloudflare_routes_taak("toevoegen", "bestaat-niet")
        self.assertIn("geweigerd", uit)
        add.assert_not_called()

    @patch("platform_admin.cloudflare.add_staging_routes")
    def test_toevoegen_voor_bestaande_bakkerij_mag(self, add: MagicMock) -> None:
        add.return_value = CloudflareResult(success=True, message="ok", routes_added=["x"])
        self.assertEqual(cloudflare_routes_taak("toevoegen", "live-bakker"), "ok")


class UitkomstTests(TestCase):
    """Koude blik 622a82a62 (middel 1): een Cloudflare-fout komt terug op het scherm."""

    def setUp(self) -> None:
        from core.models import Tenant

        Tenant.objects.create(name="Nieuw", slug="nieuw")

    @patch("platform_admin.cloudflare.add_staging_routes")
    def test_mislukking_staat_als_fout_klaar(self, add: MagicMock) -> None:
        add.return_value = CloudflareResult(success=False, message="403 van Cloudflare")
        with self.assertLogs("platform_admin.tasks", level="ERROR"):
            cloudflare_routes_taak("toevoegen", "nieuw")
        uit = _u("nieuw")
        self.assertEqual(uit["status"], "fout")
        self.assertIn("403", uit["melding"])

    @patch("platform_admin.cloudflare.add_staging_routes", side_effect=RuntimeError("token kwijt"))
    def test_uitzondering_staat_als_fout_klaar(self, _add: MagicMock) -> None:
        with self.assertLogs("platform_admin.tasks", level="ERROR"):
            self.assertIn("fout", cloudflare_routes_taak("toevoegen", "nieuw"))
        self.assertIn("token kwijt", _u("nieuw")["melding"])

    @patch("platform_admin.tasks.cloudflare_routes_taak.apply_async")
    def test_aanvraag_zet_wacht(self, _apply: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            vraag_routes_aan("toevoegen", "nieuw")
        self.assertEqual(_u("nieuw")["status"], "wacht")

    def test_geen_uitkomst_voor_rare_slug(self) -> None:
        self.assertIsNone(routes_uitkomst("a/b"))


class AanvraagTests(TestCase):
    @patch("platform_admin.tasks.cloudflare_routes_taak.apply_async")
    def test_taak_na_commit_op_de_beheerqueue(self, apply_async: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            melding = vraag_routes_aan("toevoegen", "nieuw")
        apply_async.assert_called_once_with(("toevoegen", "nieuw"), queue=QUEUE)
        self.assertEqual(QUEUE, "beheer")
        self.assertIn("nieuw.madeflow.nl", melding)

    @patch("platform_admin.tasks.cloudflare_routes_taak.apply_async")
    def test_geen_taak_bij_ongeldige_slug(self, apply_async: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            melding = vraag_routes_aan("toevoegen", "")
        apply_async.assert_not_called()
        self.assertIn("geen routes", melding)


class ProvisionTests(TestCase):
    @patch("platform_admin.cloudflare.add_staging_routes")
    @patch("platform_admin.tasks.cloudflare_routes_taak.apply_async")
    def test_web_roept_cloudflare_niet_zelf_aan(
        self, apply_async: MagicMock, add: MagicMock
    ) -> None:
        from platform_admin.tenant_service import delete_tenant, provision_tenant

        with self.captureOnCommitCallbacks(execute=True):
            prov = provision_tenant(
                name="Bakkerij Taak", admin_email="taak@example.com", admin_password="x-Geheim-123!"
            )
        add.assert_not_called()
        apply_async.assert_called_once_with(("toevoegen", "bakkerij-taak"), queue="beheer")
        self.assertTrue(any("beheer-worker" in m for m in prov.messages))

        apply_async.reset_mock()
        with self.captureOnCommitCallbacks(execute=True):
            delete_tenant(prov.tenant)
        apply_async.assert_called_once_with(("verwijderen", "bakkerij-taak"), queue="beheer")
