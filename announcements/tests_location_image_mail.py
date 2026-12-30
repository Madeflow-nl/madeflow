"""Formulier, mailblok en view: mededeling per afhaallocatie en met foto."""

from __future__ import annotations

from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace

from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context, Template
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from announcements.constants import CHANNEL_READY_FOR_PICKUP
from announcements.forms import ANNOUNCEMENT_IMAGE_MAX_BYTES, AnnouncementForm
from announcements.models import Announcement
from announcements.services_image import apply_announcement_image
from core.test_base import MadeFlowTestCase
from core.test_utils import TempMediaMixin
from orders.models import PickupLocation

TODAY = timezone.localdate()
HTML_TAG_SRC = "{% load announcements_tags %}{% announcement_block_for channel %}"
TXT_TAG_SRC = "{% load announcements_tags %}{% announcement_block_text_for channel %}"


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


class AnnouncementFormImageTests(MadeFlowTestCase):
    def _data(self) -> dict[str, object]:
        return {
            "title": "Winkel",
            "body": "Kom kijken",
            "start_date": "2026-11-06",
            "end_date": "2026-11-06",
            "is_active": "on",
            "show_in_ready_for_pickup": "on",
        }

    def test_valid_image_accepted(self) -> None:
        form = AnnouncementForm(self._data(), {"image": _png_upload()}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNotNone(form.cleaned_data["image"])

    def test_non_image_rejected(self) -> None:
        fake = SimpleUploadedFile("x.png", b"geen plaatje", content_type="image/png")
        form = AnnouncementForm(self._data(), {"image": fake}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_too_large_image_rejected(self) -> None:
        upload = _png_upload()
        upload.size = ANNOUNCEMENT_IMAGE_MAX_BYTES + 1
        form = AnnouncementForm(self._data(), {"image": upload}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_bmp_rejected_by_format_allowlist(self) -> None:
        buffer = BytesIO()
        Image.new("RGB", (10, 10), "white").save(buffer, format="BMP")
        upload = SimpleUploadedFile("x.bmp", buffer.getvalue(), content_type="image/bmp")
        form = AnnouncementForm(self._data(), {"image": upload}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_truncated_jpeg_rejected_before_save(self) -> None:
        buffer = BytesIO()
        Image.effect_noise((400, 400), 60).convert("RGB").save(buffer, format="JPEG")
        upload = SimpleUploadedFile(
            "kapot.jpg", buffer.getvalue()[:3000], content_type="image/jpeg"
        )
        form = AnnouncementForm(self._data(), {"image": upload}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_location_allowed_without_blocking(self) -> None:
        salie = PickupLocation.objects.create(tenant=self.tenant, name="Salie")
        data = self._data() | {"pickup_locations": [salie.pk]}
        form = AnnouncementForm(data, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)


class MailBlockLocationImageTests(TempMediaMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.salie = PickupLocation.objects.create(tenant=self.tenant, name="Salie")
        self.bakkerij = PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij")
        self.ann = _make(self.tenant, title="De winkel van Salie", body="Mooie boeken")
        self.ann.pickup_locations.add(self.salie)
        apply_announcement_image(self.ann, _png_upload(), remove=False)

    def _render(self, src: str, location: PickupLocation | None) -> str:
        order = SimpleNamespace(tenant=self.tenant, pickup_location=location)
        ctx = {"channel": CHANNEL_READY_FOR_PICKUP, "order": order}
        return Template(src).render(Context(ctx))

    def test_salie_mail_shows_text_and_absolute_image(self) -> None:
        html = self._render(HTML_TAG_SRC, self.salie)

        self.assertIn("De winkel van Salie", html)
        self.assertIn(f'src="https://{self.tenant.get_shop_domain()}/', html)
        self.assertIn(self.ann.image.name, html)

    def test_other_location_mail_shows_nothing(self) -> None:
        html = self._render(HTML_TAG_SRC, self.bakkerij)

        self.assertNotIn("De winkel van Salie", html)
        self.assertNotIn("<img", html)

    def test_delivery_mail_shows_nothing(self) -> None:
        self.assertNotIn("De winkel van Salie", self._render(HTML_TAG_SRC, None))

    def test_invoice_mail_ignores_order_location(self) -> None:
        order = SimpleNamespace(tenant=self.tenant, pickup_location=self.salie)
        ctx = {"channel": CHANNEL_READY_FOR_PICKUP, "order": order, "invoice": object()}

        html = Template(HTML_TAG_SRC).render(Context(ctx))

        self.assertNotIn("De winkel van Salie", html)

    def test_text_variant_follows_location(self) -> None:
        self.assertIn("De winkel van Salie", self._render(TXT_TAG_SRC, self.salie))
        self.assertNotIn("De winkel van Salie", self._render(TXT_TAG_SRC, self.bakkerij))


class CreateViewImageTests(TempMediaMixin, MadeFlowTestCase):
    def test_create_with_location_and_photo(self) -> None:
        salie = PickupLocation.objects.create(tenant=self.tenant, name="Salie")
        data = {
            "title": "De winkel van Salie",
            "body": "Kom kijken",
            "start_date": "2026-11-06",
            "end_date": "2026-11-06",
            "is_active": "on",
            "show_in_ready_for_pickup": "on",
            "pickup_locations": [salie.pk],
            "image": _png_upload(),
        }

        response = self.client.post(reverse("announcements:create"), data)

        self.assertEqual(response.status_code, 302)
        ann = Announcement.objects.get(tenant=self.tenant, title="De winkel van Salie")
        self.assertTrue(ann.image.name.endswith(".jpg"))
        self.assertEqual(list(ann.pickup_locations.all()), [salie])
