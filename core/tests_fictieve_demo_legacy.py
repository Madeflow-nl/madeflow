"""Bestaande seedroutes mogen een afzonderlijke dataset nooit veranderen."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import override_settings

from core.management.commands.refresh_demo_orders import Command as RefreshCommand
from core.management.commands.seed_demo_data import Command as SeedCommand
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from products.models import Product


@override_settings(DEBUG=True)
class FictieveDemoLegacyTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.filter(pk__in=[self.tenant.pk, self.other_tenant.pk]).update(is_demo=True)
        Tenant.objects.filter(pk=self.tenant.pk).update(demo_dataset="fictief-v1")
        self.tenant.refresh_from_db()
        self.product = Product.objects.create(tenant=self.tenant, name="Bewaren", sku="BEWAAR")
        directory = TemporaryDirectory(prefix="fictieve-legacy-")
        self.addCleanup(directory.cleanup)
        self.media = Path(directory.name)
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        (self.media / "bewaren.txt").write_bytes(b"ongewijzigd")

    def test_seed_rejects_every_mode_before_identity_or_clear(self) -> None:
        for options in ({}, {"dry_run": True}, {"clear": True}, {"clear": True, "no_seed": True}):
            with (
                self.subTest(options=options),
                patch.object(
                    SeedCommand, "_ensure_demo_user", side_effect=AssertionError("identity")
                ),
                patch.object(SeedCommand, "_clear_all", side_effect=AssertionError("clear")),
                patch(
                    "core.management.commands.seed_demo_data.get_demo_user",
                    side_effect=AssertionError("identity lookup"),
                ),
                self.assertRaisesMessage(CommandError, "dataset"),
            ):
                call_command(
                    "seed_demo_data", tenant_id=self.tenant.pk, stdout=StringIO(), **options
                )
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, "Bewaren")
        self.assertEqual((self.media / "bewaren.txt").read_bytes(), b"ongewijzigd")

    def test_seed_rejects_unknown_dataset_too(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(demo_dataset="toekomstige-versie")
        with self.assertRaisesMessage(CommandError, "dataset"):
            call_command("seed_demo_data", tenant_id=self.tenant.pk, dry_run=True)

    def test_seed_rechecks_marker_after_an_earlier_tenant_read(self) -> None:
        self.tenant.demo_dataset = ""
        with (
            patch.object(SeedCommand, "_get_tenant", return_value=self.tenant),
            self.assertRaisesMessage(CommandError, "dataset"),
        ):
            call_command(
                "seed_demo_data", tenant_id=self.tenant.pk, dry_run=True, stdout=StringIO()
            )

    def test_refresh_selects_only_unmarked_demo_tenants(self) -> None:
        with patch.object(RefreshCommand, "_refresh_tenant") as refresh:
            call_command("refresh_demo_orders", stdout=StringIO())
        self.assertEqual(
            [call.args[0].pk for call in refresh.call_args_list], [self.other_tenant.pk]
        )

    def test_direct_refresh_rechecks_database_even_with_stale_tenant(self) -> None:
        self.tenant.demo_dataset = ""  # Een eerdere selectie mag de DB-markering niet omzeilen.
        command = RefreshCommand(stdout=StringIO())
        for dry_run in (False, True):
            with (
                self.subTest(dry_run=dry_run),
                patch.object(command, "_close_old_orders", side_effect=AssertionError("write")),
            ):
                command._refresh_tenant(self.tenant, dry_run)
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, "Bewaren")
        self.assertEqual((self.media / "bewaren.txt").read_bytes(), b"ongewijzigd")
