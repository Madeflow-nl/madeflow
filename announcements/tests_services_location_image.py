"""Services: mededeling per afhaallocatie en foto klaarmaken."""

from __future__ import annotations

import shutil
import tempfile
from datetime import timedelta
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from PIL import Image

from announcements.constants import CHANNEL_READY_FOR_PICKUP
from announcements.models import Announcement
from announcements.services import active_announcements_for_location
from announcements.services_image import (
    ANNOUNCEMENT_IMAGE_MAX_WIDTH,
    apply_announcement_image,
    prepare_announcement_image,
)
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation

TODAY = timezone.localdate()
MEDIA_ROOT = tempfile.mkdtemp(prefix="mededeling-foto-tests-")


def _png_upload(width: int = 40, height: int = 20, name: str = "winkel.png") -> SimpleUploadedFile:
    buffer = BytesIO()
    Image.new("RGBA", (width, height), (200, 100, 50, 255)).save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def _make(tenant, **overrides) -> Announcement:  # type: ignore[no-untyped-def]
    defaults: dict[str, object] = {
        "tenant": tenant,
        "title": "Winkel",
        "body": "Kom kijken",
        "start_date": TODAY - timedelta(days=1),
        "end_date": TODAY + timedelta(days=1),
        "is_active": True,
        "show_in_ready_for_pickup": True,
    }
    defaults.update(overrides)
    return Announcement.objects.create(**defaults)


class LocationFilterServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.salie = PickupLocation.objects.create(tenant=self.tenant, name="Salie")
        self.bakkerij = PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij")
        self.algemeen = _make(self.tenant, title="Voor iedereen")
        self.alleen_salie = _make(self.tenant, title="Alleen Salie")
        self.alleen_salie.pickup_locations.add(self.salie)

    def _titles(self, location: PickupLocation | None) -> list[str]:
        qs = active_announcements_for_location(self.tenant, CHANNEL_READY_FOR_PICKUP, location)
        return list(qs.values_list("title", flat=True))

    def test_salie_order_gets_general_and_salie_announcement(self) -> None:
        self.assertEqual(self._titles(self.salie), ["Voor iedereen", "Alleen Salie"])

    def test_other_location_does_not_get_salie_announcement(self) -> None:
        self.assertEqual(self._titles(self.bakkerij), ["Voor iedereen"])

    def test_no_location_gets_only_general(self) -> None:
        self.assertEqual(self._titles(None), ["Voor iedereen"])

    def test_announcement_with_two_locations_appears_once(self) -> None:
        self.alleen_salie.pickup_locations.add(self.bakkerij)

        self.assertEqual(self._titles(self.salie), ["Voor iedereen", "Alleen Salie"])


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ImageServiceTests(MadeFlowTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def test_prepare_converts_to_jpeg_and_keeps_ratio(self) -> None:
        result = prepare_announcement_image(_png_upload(2400, 1200))

        img = Image.open(BytesIO(result.read()))
        self.assertEqual(img.format, "JPEG")
        self.assertEqual(img.size, (ANNOUNCEMENT_IMAGE_MAX_WIDTH, 600))
        self.assertEqual(result.name, "winkel.jpg")

    def test_prepare_does_not_upscale_small_photo(self) -> None:
        result = prepare_announcement_image(_png_upload(300, 200))

        self.assertEqual(Image.open(BytesIO(result.read())).size, (300, 200))

    def test_prepare_puts_transparency_on_white(self) -> None:
        buffer = BytesIO()
        Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("leeg.png", buffer.getvalue(), content_type="image/png")

        result = Image.open(BytesIO(prepare_announcement_image(upload).read()))
        pixel = result.convert("L").getpixel((5, 5))

        assert isinstance(pixel, int)
        self.assertGreater(pixel, 245)

    def test_prepare_applies_exif_orientation(self) -> None:
        buffer = BytesIO()
        exif = Image.Exif()
        exif[0x0112] = 6  # 90 graden gedraaid
        Image.new("RGB", (60, 30), "white").save(buffer, format="JPEG", exif=exif)
        upload = SimpleUploadedFile("staand.jpg", buffer.getvalue(), content_type="image/jpeg")

        result = prepare_announcement_image(upload)

        self.assertEqual(Image.open(BytesIO(result.read())).size, (30, 60))

    def test_apply_sets_replaces_and_removes(self) -> None:
        ann = _make(self.tenant)

        apply_announcement_image(ann, _png_upload(name="eerste.png"), remove=False)
        first = ann.image.name
        self.assertTrue(first.endswith(".jpg"))
        self.assertIn(f"tenants/{self.tenant.pk}/announcements/", first)

        apply_announcement_image(ann, _png_upload(name="tweede.png"), remove=False)
        self.assertNotEqual(ann.image.name, first)
        # Oud bestand blijft: al verstuurde mails verwijzen er nog naar.
        self.assertTrue(ann.image.storage.exists(first))

        second = ann.image.name
        apply_announcement_image(ann, None, remove=True)
        ann.refresh_from_db()
        self.assertFalse(ann.image)
        self.assertTrue(ann.image.storage.exists(second))

    def test_apply_without_upload_or_remove_keeps_photo(self) -> None:
        ann = _make(self.tenant)
        apply_announcement_image(ann, _png_upload(), remove=False)
        name = ann.image.name

        apply_announcement_image(ann, None, remove=False)

        ann.refresh_from_db()
        self.assertEqual(ann.image.name, name)
