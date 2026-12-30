"""Forms for branding settings tabs (uitstraling, teksten, socials)."""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext as _

from branding.model_choices import FONT_PRESET_CHOICES
from branding.models.keurmerk import valideer_https_link
from core.forms import SanitizedCharField, TenantForm
from core.validators import validate_uploaded_thanks_video

_FONT_PRESET_KEYS = {key for key, _label in FONT_PRESET_CHOICES}

THANKS_VIDEO_EXTENSIONS = {"mp4", "webm", "gif"}
THANKS_VIDEO_MAX_BYTES = 10 * 1024 * 1024  # 10 MB
IMAGE_MAX_BYTES = 5 * 1024 * 1024  # 5 MB voor logo/hero


def _validate_image_size(upload: UploadedFile | None) -> UploadedFile | None:
    """Grootte-check voor een geuploade afbeelding (fail-closed bij onbekende grootte).

    ``forms.ImageField`` valideert via Pillow al dat het echt een afbeelding is;
    deze helper bewaakt enkel de bovengrens.
    """
    if upload is None:
        return None
    if upload.size is None or upload.size > IMAGE_MAX_BYTES:
        raise forms.ValidationError(_("Maximaal 5 MB."))
    return upload


class UitstralingForm(TenantForm):
    color_accent = forms.CharField(max_length=7, required=False)
    # Webshop-scoped kleur-overrides; leeg = afgeleid. Hex-validatie loopt via
    # brandkit.full_clean() in de view, net als color_accent (één pad).
    shop_color_background = forms.CharField(max_length=7, required=False)
    shop_color_tile = forms.CharField(max_length=7, required=False)
    font_preset = forms.CharField(max_length=50, required=False)
    # logo/hero als ImageField: Pillow weigert niet-afbeeldingen server-side
    # (fail-closed, niet afhankelijk van de Caddy-header), + grootte-check.
    logo = forms.ImageField(required=False)
    hero_image = forms.ImageField(required=False)
    clear_hero_image = forms.BooleanField(required=False)
    thanks_video = forms.FileField(required=False)
    clear_thanks_video = forms.BooleanField(required=False)
    review_url = forms.URLField(required=False, assume_scheme="https")
    hero_layout = forms.CharField(max_length=20, required=False)
    # Websiteontwerp (docs/features/website-stekkerdoos.md); leeg = ongewijzigd laten.
    website_ontwerp = forms.CharField(max_length=20, required=False)

    def clean_website_ontwerp(self) -> str:
        """Alleen een bekend ontwerp; leeg betekent: niet meegestuurd, niets veranderen."""
        from branding.models.ontwerp import ONTWERP_KAARTJES

        value = (self.cleaned_data.get("website_ontwerp") or "").strip()
        if value and value not in {waarde for waarde, _n, _o in ONTWERP_KAARTJES}:
            raise forms.ValidationError(_("Onbekend websiteontwerp."))
        return value

    def clean_hero_layout(self) -> str:
        """Alleen een bekende stand; onbekend of leeg valt terug op de standaard."""
        from branding.models import BrandKit

        geldig = {waarde for waarde, _ in BrandKit.HERO_LAYOUT_CHOICES}
        value = (self.cleaned_data.get("hero_layout") or "").strip()
        if value and value not in geldig:
            raise forms.ValidationError(_("Onbekende hero-stand."))
        return value or BrandKit.HERO_LAYOUT_OP_FOTO

    def clean_font_preset(self) -> str:
        """Buitendeur (B6, #12): alleen een bekende preset of leeg; geen vrije waarde."""
        value = (self.cleaned_data.get("font_preset") or "").strip()
        if value and value not in _FONT_PRESET_KEYS:
            raise forms.ValidationError(_("Onbekende lettertype-preset."))
        return value

    def clean_logo(self) -> UploadedFile | None:
        return _validate_image_size(self.cleaned_data.get("logo"))

    def clean_hero_image(self) -> UploadedFile | None:
        return _validate_image_size(self.cleaned_data.get("hero_image"))

    def clean_thanks_video(self) -> UploadedFile | None:
        """Controleer metadata, grootte en werkelijke bestandsinhoud."""
        upload: UploadedFile | None = self.cleaned_data.get("thanks_video")
        if upload is None:
            return None
        extension = (upload.name or "").rsplit(".", 1)[-1].lower()
        if extension not in THANKS_VIDEO_EXTENSIONS:
            raise forms.ValidationError(_("Alleen mp4, webm of gif."))
        content_type = (upload.content_type or "").lower()
        if not (content_type.startswith("video/") or content_type == "image/gif"):
            raise forms.ValidationError(_("Alleen mp4, webm of gif."))
        if upload.size is None or upload.size > THANKS_VIDEO_MAX_BYTES:
            # size None = niet verifieerbaar -> fail-closed
            raise forms.ValidationError(_("Maximaal 10 MB."))
        validate_uploaded_thanks_video(upload)
        return upload


class TextenForm(TenantForm):
    hero_title = forms.CharField(max_length=200, required=False)
    app_title = forms.CharField(max_length=120, required=False)
    tagline = forms.CharField(max_length=255, required=False)
    about_text = SanitizedCharField(widget=forms.Textarea, required=False)
    about_photo_caption = forms.CharField(max_length=80, required=False)
    about_heading = forms.CharField(max_length=200, required=False)
    about_link_url = forms.URLField(required=False, assume_scheme="https")
    about_link_text = forms.CharField(max_length=60, required=False)
    order_welcome_line1 = forms.CharField(max_length=200, required=False)
    order_welcome_line2 = forms.CharField(max_length=300, required=False)
    order_welcome_line3 = forms.CharField(max_length=200, required=False)
    cancellation_message = forms.CharField(widget=forms.Textarea, required=False)
    clear_about_image = forms.BooleanField(required=False)
    clear_welcome_image = forms.BooleanField(required=False)
    # De bakker (docs/features/winkelweergave.md): naam en vierkant portret.
    bakker_naam = forms.CharField(max_length=60, required=False)
    bakker_portret = forms.ImageField(required=False)
    clear_bakker_portret = forms.BooleanField(required=False)
    tip_aan = forms.BooleanField(required=False)
    tip_kop = forms.CharField(max_length=60, required=False)
    # Welkomstscherm (docs/features/account-aanmaken.md); leeg = standaardzin.
    welkom_intro = forms.CharField(max_length=300, required=False)
    welkom_bestel_uitleg = forms.CharField(max_length=300, required=False)
    maandbericht_tekst = forms.CharField(max_length=300, required=False)
    verkooppunten_intro = forms.CharField(max_length=300, required=False)

    def clean_bakker_portret(self) -> UploadedFile | None:
        return _validate_image_size(self.cleaned_data.get("bakker_portret"))


class SocialsForm(TenantForm):
    social_instagram = forms.URLField(required=False, assume_scheme="https")
    social_facebook = forms.URLField(required=False, assume_scheme="https")
    social_tiktok = forms.URLField(required=False, assume_scheme="https")
    whatsapp_number = forms.CharField(max_length=20, required=False)
    # Biologisch keurmerk (docs/features/winkelpaginas.md): letterlijk van de bakker.
    keurmerk_orgaan = forms.CharField(max_length=80, required=False)
    keurmerk_nummer = forms.CharField(max_length=60, required=False)
    keurmerk_code = forms.CharField(max_length=20, required=False)
    keurmerk_link = forms.URLField(max_length=300, required=False, assume_scheme="https")

    def clean_keurmerk_link(self) -> str:
        """Alleen https: de link staat op de website van de bakker (vangnet op het model)."""
        link = str(self.cleaned_data.get("keurmerk_link") or "")
        try:
            valideer_https_link(link)
        except ValidationError as exc:
            raise forms.ValidationError(_("Alleen een https-link.")) from exc
        return link

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        nummer = str(data.get("keurmerk_nummer") or "").strip()
        if nummer and not str(data.get("keurmerk_code") or "").strip():
            self.add_error(
                "keurmerk_code",
                _(
                    "Vul ook de code van de controle-instantie in (bijv. NL-BIO-01); "
                    "zonder code mag het EU-biologo niet op je website."
                ),
            )
        return data

    def clean_whatsapp_number(self) -> str:
        """Zet het nummer om naar wat een WhatsApp-link nodig heeft: landcode, alleen cijfers.

        Een bakker vult zijn nummer in zoals hij het kent (``06 12345678``,
        ``+31 6 12345678``). ``wa.me`` werkt alleen met de landcode ervoor en
        zonder plus, spaties of streepjes; met ``0612345678`` opent de knop niets.
        Een nummer dat met een enkele nul begint is een Nederlands nummer.
        """
        ruw = (self.cleaned_data.get("whatsapp_number") or "").strip()
        if not ruw:
            return ""
        cijfers = re.sub(r"\D", "", ruw)
        if cijfers.startswith("00"):
            cijfers = cijfers[2:]
        elif cijfers.startswith("0"):
            cijfers = "31" + cijfers[1:]
        if not 9 <= len(cijfers) <= 15:
            raise forms.ValidationError(
                _("Vul een geldig WhatsApp-nummer in, bijvoorbeeld 06 12345678.")
            )
        return cijfers


class ShowcaseCardForm(TenantForm):
    """Form for creating and editing showcase cards.

    showcase_id is required=False omdat add geen ID heeft; edit wel.
    """

    showcase_id = forms.IntegerField(required=False)
    showcase_quote = forms.CharField(max_length=500)
    showcase_caption = forms.CharField(max_length=200, required=False)
    showcase_signature = forms.CharField(max_length=200, required=False)
    showcase_active = forms.BooleanField(required=False)


class ShowcaseDeleteForm(TenantForm):
    showcase_id = forms.IntegerField()


class ShowcaseReorderForm(TenantForm):
    showcase_id = forms.IntegerField()
    direction = forms.ChoiceField(choices=[("up", "Up"), ("down", "Down")])
