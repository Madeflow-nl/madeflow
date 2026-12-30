"""Settings tab views for branding: uitstraling and socials."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest

from branding.models import BrandKit
from branding.models.ontwerp import ONTWERP_KAARTJES
from branding.services import FONT_PRESET_MAP, derive_palette, get_all_presets_google_fonts_url
from core.services.activity_log import log_activity
from core.views_settings_base import SettingsTabView

from .forms import SocialsForm, UitstralingForm

# Mapping from derive_palette() keys to BrandKit model field names
PALETTE_TO_FIELD: dict[str, str] = {
    "accent_light": "color_accent_light",
    "background": "color_background",
    "background_light": "color_background_light",
    "background_dark": "color_background_dark",
    "text_accent": "color_text_accent",
    "text": "color_text",
    "text_light": "color_text_light",
    "border": "color_border",
    "border_light": "color_border_light",
    "success": "color_success",
    "warning": "color_warning",
    "danger": "color_danger",
}


class UitstralingSettingsView(SettingsTabView):
    tab_slug = "uitstraling"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        brandkit = BrandKit.load(tenant)
        thanks_video_filename = (
            PurePosixPath(brandkit.thanks_video.name).name if brandkit.thanks_video else ""
        )
        return {
            "font_presets": FONT_PRESET_MAP,
            "hero_layout_choices": BrandKit.HERO_LAYOUT_CHOICES,
            "all_presets_fonts_url": get_all_presets_google_fonts_url(),
            "thanks_video_filename": thanks_video_filename,
            # Overlap zichtbaar maken: leeg veld valt terug op de Google
            # Reviews-koppeling (zelfde bron als effective_review_url).
            "has_google_reviews_link": bool(tenant.google_place_id),
            # Het ontwerp geldt alleen met het website-thema aan; anders geen keuze tonen.
            "ontwerp_kaartjes": ONTWERP_KAARTJES if tenant.website_theme_enabled else (),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        """Handle uitstraling (appearance) tab submission.

        Uses Option B error strategy: non-logo fields are always saved.
        If a logo upload fails validation, a specific error toast is shown
        while the other settings are preserved.
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        form = UitstralingForm(request.POST, request.FILES, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"  # geen "Instellingen opgeslagen" naast de foutmelding

        d = form.cleaned_data
        brandkit = BrandKit.load(tenant)

        brandkit.color_accent = d["color_accent"] or brandkit.color_accent
        brandkit.font_preset = d["font_preset"]
        brandkit.review_url = d["review_url"]
        brandkit.hero_layout = d["hero_layout"]
        if d["website_ontwerp"]:
            brandkit.website_ontwerp = d["website_ontwerp"]
        # Webshop-scoped kleuren: leeg veld = wissen (direct toewijzen, geen
        # `or`-behoud) zodat de afgeleide kleur weer doorvalt in get_color_tokens.
        brandkit.shop_color_background = d["shop_color_background"]
        brandkit.shop_color_tile = d["shop_color_tile"]

        # Derive full K5 palette from accent color
        if brandkit.color_accent:
            palette = derive_palette(brandkit.color_accent)
            for palette_key, field_name in PALETTE_TO_FIELD.items():
                setattr(brandkit, field_name, palette[palette_key])

            # Clear button overrides so get_color_tokens() derivation wins
            brandkit.color_button = None
            brandkit.color_text_button = None
            brandkit.color_button_hover = None

        try:
            brandkit.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return "handled"  # geen "Instellingen opgeslagen" naast de foutmelding

        # Save non-logo fields first (always succeeds)
        brandkit.save()

        # Uploads zijn al server-side gevalideerd door de form (ImageField +
        # grootte): lees uit cleaned_data, niet rauw uit request.FILES.
        if d["logo"]:
            brandkit.logo = d["logo"]
            brandkit.save()

        if d["clear_hero_image"]:
            brandkit.hero_image = None
            brandkit.save()
        if d["hero_image"]:
            brandkit.hero_image = d["hero_image"]
            brandkit.save()

        # Bedank-filmpje via cleaned_data (drie checks in clean_thanks_video)
        if d["clear_thanks_video"]:
            brandkit.thanks_video = None
            brandkit.save()
        if d["thanks_video"]:
            brandkit.thanks_video = d["thanks_video"]
            brandkit.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: uitstraling",
            request=request,
        )
        return None


class SocialsSettingsView(SettingsTabView):
    tab_slug = "socials"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        return {}

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = SocialsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return None

        d = form.cleaned_data
        tenant.social_instagram = d["social_instagram"]
        tenant.social_facebook = d["social_facebook"]
        tenant.social_tiktok = d["social_tiktok"]

        brandkit = BrandKit.load(tenant)
        brandkit.whatsapp_number = d["whatsapp_number"]
        for veld in ("keurmerk_orgaan", "keurmerk_nummer", "keurmerk_code", "keurmerk_link"):
            setattr(brandkit, veld, d[veld].strip())

        try:
            tenant.full_clean()
            brandkit.full_clean()
        except ValidationError as e:
            for field, field_errs in e.message_dict.items():
                for err in field_errs:
                    messages.error(request, f"{field}: {err}")
            return None

        tenant.save()
        brandkit.save()

        log_activity(
            tenant=tenant,
            actor=request.user,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Tab: socials",
            request=request,
        )
        return None
