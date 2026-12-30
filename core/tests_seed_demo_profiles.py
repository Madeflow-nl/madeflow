"""Demoprofielen volgen een expliciete keuze, nooit een toevallig tenant-ID."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import override_settings

from branding.models import BrandKit
from core.management.commands.seed_demo_data import Command
from core.models import Tenant
from core.test_base import TwoTenantTestCase


@override_settings(
    DEBUG=True,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class SeedDemoProfileTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.media = Path(directory.name)
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.command = Command(stdout=StringIO())
        self.command._verbosity = 0

    def test_default_does_not_depend_on_tenant_four(self) -> None:
        fourth, _ = Tenant.objects.get_or_create(
            pk=4, defaults={"name": "Vier", "slug": "vier", "is_demo": True}
        )
        self.assertNotEqual(fourth.pk, self.tenant.pk)
        for tenant in (fourth, self.tenant):
            self.command._seed_tenant_details(tenant)
            tenant.refresh_from_db()
            self.assertEqual(tenant.name, "Bakkerij De Volle Halm")
            self.assertEqual(tenant.order_prefix, "VHA")

    def test_both_profiles_set_tenant_and_branding_and_preserve_configuration(self) -> None:
        self.tenant.notification_email = "beheer@example.com"
        self.tenant.save(update_fields=["notification_email"])
        before = (self.tenant.slug, self.tenant.domain, self.tenant.notification_email)
        for profile, name, prefix in (
            ("krakeling", "De Krakeling", "KRA"),
            ("standaard", "De Volle Halm", "VHA"),
        ):
            for _ in range(2):
                with (
                    self.subTest(profile=profile),
                    patch("core.management.commands.seed_demo_data.SEED_IMAGES_DIR") as fixtures,
                    patch("PIL.ImageFont.truetype", side_effect=AssertionError),
                ):
                    fixtures.__truediv__.side_effect = AssertionError("Geen fixture nodig")
                    self.command._seed_tenant_details(self.tenant, profile_name=profile)
                    self.command._seed_brandkit(
                        self.tenant, profile_name=profile, synthetic_images=True
                    )
                self.tenant.refresh_from_db()
                kit = BrandKit.objects.for_tenant(self.tenant).get()
                self.assertEqual(self.tenant.name, f"Bakkerij {name}")
                self.assertEqual(kit.app_title, name)
                self.assertEqual(self.tenant.order_prefix, prefix)
                self.assertEqual(
                    (self.tenant.slug, self.tenant.domain, self.tenant.notification_email), before
                )

    def test_unknown_profile_is_rejected_before_queries_or_storage(self) -> None:
        for as_flag in (True, False):
            args = ["--profile", "onbekend"] if as_flag else []
            kwargs = {} if as_flag else {"profile": "onbekend"}
            with (
                self.subTest(as_flag=as_flag),
                self.assertNumQueries(0),
                self.assertRaises(CommandError),
            ):
                call_command(
                    "seed_demo_data",
                    *args,
                    tenant_id=self.tenant.pk,
                    clear=True,
                    no_seed=True,
                    stdout=StringIO(),
                    **kwargs,
                )
        self.assertEqual(list(self.media.rglob("*")), [])

    def test_profile_values_are_fresh_for_each_call(self) -> None:
        profile = self.command._get_profile("krakeling")
        profile["name"] = "Aangepast"
        self.assertEqual(self.command._get_profile("krakeling")["name"], "Bakkerij De Krakeling")
        self.assertEqual(self.command._get_profile()["name"], "Bakkerij De Volle Halm")
