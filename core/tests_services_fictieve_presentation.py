"""Eigen demotekst en lokaal gegenereerde beelden blijven binnen de geselecteerde tenant."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import override_settings
from PIL import Image

from branding.models import BrandKit, ShowcaseCard
from core.models import Tenant
from core.services._fictieve_demo_catalog import _seed_catalog
from core.services._fictieve_demo_presentation import _seed_presentation
from core.test_base import TwoTenantTestCase


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class FictievePresentationTests(TwoTenantTestCase):
    def test_own_branding_and_images_preserve_routing_and_other_tenant(self) -> None:
        directory = TemporaryDirectory(prefix="fictieve-presentatie-")
        self.addCleanup(directory.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=Path(directory.name)))
        demo = Tenant.objects.create(name="Lege demo", slug="presentatiedemo", is_demo=True)
        before = Tenant.objects.filter(pk=self.other_tenant.pk).values().get()
        catalog = _seed_catalog(demo)
        routing = (demo.slug, demo.domain, demo.notification_email, demo.email_provider)
        with patch("PIL.ImageFont.truetype", side_effect=AssertionError("Geen fontbron nodig")):
            _seed_presentation(demo, catalog)
        demo.refresh_from_db()
        self.assertEqual(demo.name, "MadeFlow (DEMO)")
        self.assertEqual(demo.iban, "DEMO-GEEN-REKENING")
        self.assertEqual(
            (demo.slug, demo.domain, demo.notification_email, demo.email_provider), routing
        )
        kit = BrandKit.objects.get(tenant=demo)
        self.assertIn("fictief", kit.about_text)
        self.assertIn("DEMO", kit.packbon_company_block_text)
        card = ShowcaseCard.objects.get(tenant=demo)
        fields = [kit.logo, kit.hero_image, kit.favicon, kit.apple_touch_icon, card.image]
        for product in catalog.products:
            product.refresh_from_db()
            fields.append(product.image)
        for field in fields:
            self.assertTrue(field)
            assert field.name is not None
            self.assertTrue(field.name.startswith(f"tenants/{demo.pk}/"))
            with field.open("rb") as stream, Image.open(stream) as image:
                image.verify()
        self.assertEqual(Tenant.objects.filter(pk=self.other_tenant.pk).values().get(), before)
        self.assertFalse(BrandKit.objects.filter(tenant=self.other_tenant).exists())
