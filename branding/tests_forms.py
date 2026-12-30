"""Dedicated form tests for branding forms."""

from __future__ import annotations

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from core.test_base import MadeFlowTestCase

from .forms import (
    ShowcaseCardForm,
    ShowcaseDeleteForm,
    ShowcaseReorderForm,
    SocialsForm,
    TextenForm,
    UitstralingForm,
)


class UitstralingFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = UitstralingForm({"color_accent": "#ff6600"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["color_accent"], "#ff6600")

    def test_geldige_shop_kleuren(self) -> None:
        form = UitstralingForm(
            {"shop_color_background": "#2b2622", "shop_color_tile": "#f7f3ee"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["shop_color_background"], "#2b2622")
        self.assertEqual(form.cleaned_data["shop_color_tile"], "#f7f3ee")

    def test_lege_shop_kleuren_toegestaan(self) -> None:
        # required=False: leeg laten betekent "afgeleid", geen veldfout.
        form = UitstralingForm(
            {"shop_color_background": "", "shop_color_tile": ""},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["shop_color_background"], "")
        self.assertEqual(form.cleaned_data["shop_color_tile"], "")

    def test_clear_hero_image_true(self) -> None:
        form = UitstralingForm({"clear_hero_image": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["clear_hero_image"])

    def test_clear_hero_image_absent_defaults_false(self) -> None:
        form = UitstralingForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())


class UitstralingImageUploadFormTests(MadeFlowTestCase):
    """Logo/hero zijn ImageField: Pillow weigert niet-afbeeldingen server-side,
    + grootte-check (fail-closed, niet afhankelijk van de Caddy-header)."""

    @staticmethod
    def _image(size_px: int = 10, fmt: str = "PNG") -> SimpleUploadedFile:
        buf = io.BytesIO()
        Image.new("RGB", (size_px, size_px), color="red").save(buf, format=fmt)
        return SimpleUploadedFile(
            name=f"logo.{fmt.lower()}", content=buf.getvalue(), content_type="image/png"
        )

    def test_valid_logo_upload(self) -> None:
        form = UitstralingForm({}, {"logo": self._image()}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_valid_hero_upload(self) -> None:
        form = UitstralingForm({}, {"hero_image": self._image()}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_non_image_logo_rejected(self) -> None:
        # Verkapte niet-afbeelding (juiste content-type, geen echte image-bytes).
        fake = SimpleUploadedFile("logo.png", b"dit is geen plaatje", content_type="image/png")
        form = UitstralingForm({}, {"logo": fake}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("logo", form.errors)

    def test_oversized_logo_rejected(self) -> None:
        # Echt geldige afbeelding maar > 5 MB (BMP is ongecomprimeerd: 1500x1500x3).
        big = self._image(size_px=1500, fmt="BMP")
        form = UitstralingForm({}, {"logo": big}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Maximaal 5 MB", str(form.errors["logo"]))


class UitstralingThanksVideoFormTests(MadeFlowTestCase):
    """Drie upload-checks (extensie, content-type, grootte) + review_url."""

    @staticmethod
    def _video(
        name: str = "bedankt.mp4",
        content_type: str = "video/mp4",
        size: int = 1024,
    ) -> SimpleUploadedFile:
        if name.endswith(".gif"):
            buf = io.BytesIO()
            Image.new("RGB", (2, 2)).save(buf, format="GIF")
            content = buf.getvalue()
        else:
            content = b"\x00\x00\x00\x18ftypisom" + b"x" * max(0, size - 12)
        return SimpleUploadedFile(name=name, content=content, content_type=content_type)

    def test_tekst_met_video_metadata_wordt_geweigerd(self) -> None:
        from django.core.exceptions import ValidationError

        from branding.models import BrandKit

        for name, content_type in (
            ("a.mp4", "video/mp4"),
            ("a.webm", "video/webm"),
            ("a.gif", "image/gif"),
        ):
            with self.subTest(name=name):
                upload = SimpleUploadedFile(name, b"gewone tekst", content_type=content_type)
                form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("thanks_video", form.errors)
                with self.assertRaises(ValidationError):
                    BrandKit._meta.get_field("thanks_video").run_validators(upload)

    def test_webm_header_en_verkeerde_extensie(self) -> None:
        for name, accepted in (("a.webm", True), ("a.mp4", False)):
            upload = SimpleUploadedFile(name, b"\x1a\x45\xdf\xa3webm", content_type="video/webm")
            form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
            self.assertEqual(form.is_valid(), accepted, form.errors)

    def test_kapotte_gif_met_header_wordt_geweigerd(self) -> None:
        upload = SimpleUploadedFile("a.gif", b"GIF89ageen afbeelding", content_type="image/gif")
        form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_bestaand_bestand_wordt_niet_opnieuw_geopend(self) -> None:
        from branding.models import BrandKit

        kit = BrandKit(tenant=self.tenant, thanks_video="ontbrekend-oud-bestand.mp4")
        kit._meta.get_field("thanks_video").run_validators(kit.thanks_video)

    def test_valid_mp4_upload(self) -> None:
        form = UitstralingForm({}, {"thanks_video": self._video()}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["thanks_video"].name, "bedankt.mp4")

    def test_valid_gif_upload(self) -> None:
        upload = self._video(name="bedankt.gif", content_type="image/gif")
        form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
        self.assertTrue(form.is_valid())

    def test_invalid_extension_exe(self) -> None:
        upload = self._video(name="virus.exe", content_type="video/mp4")
        form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Alleen mp4, webm of gif", str(form.errors["thanks_video"]))

    def test_invalid_spoofed_content_type(self) -> None:
        upload = self._video(name="bedankt.mp4", content_type="text/plain")
        form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Alleen mp4, webm of gif", str(form.errors["thanks_video"]))

    def test_invalid_too_large(self) -> None:
        upload = self._video(size=10 * 1024 * 1024 + 1)
        form = UitstralingForm({}, {"thanks_video": upload}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Maximaal 10 MB", str(form.errors["thanks_video"]))

    def test_no_upload_is_valid(self) -> None:
        form = UitstralingForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["thanks_video"])

    def test_clear_thanks_video_checkbox(self) -> None:
        form = UitstralingForm({"clear_thanks_video": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["clear_thanks_video"])

    def test_valid_review_url(self) -> None:
        form = UitstralingForm({"review_url": "https://g.page/r/abc123/review"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["review_url"], "https://g.page/r/abc123/review")

    def test_invalid_review_url(self) -> None:
        form = UitstralingForm({"review_url": "geen-url"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("review_url", form.errors)

    def test_invalid_review_url_javascript_scheme(self) -> None:
        form = UitstralingForm({"review_url": "javascript:alert(1)"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("review_url", form.errors)


class TextenFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = TextenForm({"hero_title": "Welkom"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["hero_title"], "Welkom")

    def test_empty_is_valid(self) -> None:
        form = TextenForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())


class SocialsFormTests(MadeFlowTestCase):
    def test_valid_urls(self) -> None:
        form = SocialsForm(
            {"social_instagram": "https://instagram.com/bakker"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())

    def test_invalid_url(self) -> None:
        form = SocialsForm({"social_instagram": "not-a-url"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_keurmerk_vrij_in_te_vullen(self) -> None:
        data = {
            "keurmerk_orgaan": "Kontrollstelle Test",
            "keurmerk_nummer": "DE-ÖKO-099-12345",
            "keurmerk_code": "DE-ÖKO-099",
            "keurmerk_link": "https://voorbeeld.test/zertifikat",
        }
        form = SocialsForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["keurmerk_nummer"], "DE-ÖKO-099-12345")
        self.assertTrue(SocialsForm({}, tenant=self.tenant).is_valid())

    def test_keurmerk_link_alleen_https(self) -> None:
        for link in ("http://voorbeeld.test/c", "ftp://voorbeeld.test/c"):
            with self.subTest(link=link):
                form = SocialsForm({"keurmerk_link": link}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("keurmerk_link", form.errors)

    def test_keurmerk_nummer_zonder_code_geweigerd(self) -> None:
        form = SocialsForm({"keurmerk_nummer": "TC-123"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("keurmerk_code", form.errors)

    def test_keurmerk_te_lang_geweigerd(self) -> None:
        form = SocialsForm({"keurmerk_code": "X" * 21}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def _whatsapp(self, invoer: str) -> str:
        form = SocialsForm({"whatsapp_number": invoer}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        return str(form.cleaned_data["whatsapp_number"])

    def test_whatsapp_nummer_wordt_landcode_met_alleen_cijfers(self) -> None:
        # Melding 15 nov 2026: een 06-nummer zonder landcode stond opgeslagen en geen enkele WhatsApp-knop werkte.
        for invoer in (
            "0612345678",
            "06 12345678",
            "06-12345678",
            "+31612345678",
            "+31 6 1234 5678",
            "0031612345678",
            "31612345678",
        ):
            with self.subTest(invoer=invoer):
                self.assertEqual(self._whatsapp(invoer), "31612345678")

    def test_whatsapp_nummer_uit_een_ander_land_blijft_staan(self) -> None:
        self.assertEqual(self._whatsapp("+32 470 12 34 56"), "32470123456")

    def test_whatsapp_nummer_leeg_blijft_leeg(self) -> None:
        self.assertEqual(self._whatsapp(""), "")
        self.assertEqual(self._whatsapp("   "), "")

    def test_whatsapp_nummer_dat_geen_nummer_is_wordt_geweigerd(self) -> None:
        for invoer in ("bel mij", "0612", "1234567890123456789"):
            with self.subTest(invoer=invoer):
                form = SocialsForm({"whatsapp_number": invoer}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("whatsapp_number", form.errors)


class ShowcaseDeleteFormTests(MadeFlowTestCase):
    def test_valid_integer_showcase_id(self) -> None:
        form = ShowcaseDeleteForm({"showcase_id": "42"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["showcase_id"], 42)

    def test_invalid_missing_showcase_id(self) -> None:
        form = ShowcaseDeleteForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class ShowcaseReorderFormTests(MadeFlowTestCase):
    def test_valid_up(self) -> None:
        form = ShowcaseReorderForm({"showcase_id": "3", "direction": "up"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())

    def test_invalid_unknown_direction(self) -> None:
        form = ShowcaseReorderForm({"showcase_id": "3", "direction": "left"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class ShowcaseCardFormTests(MadeFlowTestCase):
    def test_valid_with_showcase_id(self) -> None:
        form = ShowcaseCardForm(
            {"showcase_id": "7", "showcase_quote": "Topbakker"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["showcase_id"], 7)

    def test_valid_without_showcase_id(self) -> None:
        form = ShowcaseCardForm({"showcase_quote": "Nieuwe quote"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data.get("showcase_id"))
