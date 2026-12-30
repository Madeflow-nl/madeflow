"""
Admin interface for BrandKit (singleton).
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.forms import ModelForm
from django.http import HttpRequest, HttpResponse
from django.utils.html import format_html

from core.admin import TenantFilteredAdminMixin

from .models import BrandKit
from .services import derive_palette


class BrandKitForm(ModelForm[BrandKit]):
    """Form for BrandKit with singleton validation."""

    class Meta:
        model = BrandKit
        fields = "__all__"

    def clean(self) -> dict[str, Any] | None:
        cleaned_data = super().clean()
        # Additional validation can be added here if needed
        return cleaned_data


@admin.register(BrandKit)
class BrandKitAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[BrandKit]):
    """Admin interface for BrandKit (singleton)."""

    form = BrandKitForm

    fieldsets = (
        (
            "Bakker kiest",
            {
                "fields": ("color_accent", "font_preset", "logo", "app_title", "tagline"),
                "description": "Deze waarden worden door de bakker gekozen in de settings.",
            },
        ),
        (
            "Berekende kleuren (leeg = automatisch)",
            {
                "fields": (
                    ("color_accent_light", "calculated_accent_light"),
                    ("color_background", "calculated_background"),
                    ("color_background_light", "calculated_background_light"),
                    ("color_background_dark", "calculated_background_dark"),
                    ("color_text_accent", "calculated_text_accent"),
                    ("color_text", "calculated_text"),
                    ("color_text_light", "calculated_text_light"),
                    ("color_border", "calculated_border"),
                    ("color_border_light", "calculated_border_light"),
                    ("color_text_button", "calculated_text_button"),
                    ("color_button", "calculated_button"),
                    ("color_button_hover", "calculated_button_hover"),
                ),
                "description": "Laat leeg om de automatisch berekende waarde te gebruiken. "
                "Vul alleen in om te overriden. Rechterkolom toont de berekende waarde.",
            },
        ),
        (
            "Goudtoon (website-thema en winkelweergave)",
            {
                "fields": ("theme_color_highlight",),
                "description": "De goudtoon van het website-thema en in de winkelweergave de "
                "lijn onder titels en het kader van de tip (docs/features/winkelweergave.md). "
                "Leeg = automatisch: het website-thema rekent hem uit het accent, de "
                "winkelweergave neemt de accentkleur.",
            },
        ),
        (
            "Platform vast",
            {
                "fields": ("color_success", "color_warning", "color_danger"),
                "description": "Vaste statuskleuren die niet variëren per tenant.",
            },
        ),
        (
            "UI Branding",
            {
                "fields": ("hero_image", "show_logo_above_hero"),
                "description": "Hero afbeelding en logo positie.",
            },
        ),
        (
            "Typografie (geavanceerd)",
            {
                "fields": ("font_family", "font_family_heading", "font_family_ui"),
                "description": "Geavanceerde font-instellingen. Font preset overschrijft deze velden.",
                "classes": ("collapse",),
            },
        ),
        (
            "Juridische pagina's",
            {
                "fields": ("legal_privacy", "legal_terms", "legal_cookies"),
                "description": "Inhoud voor /privacy/, /voorwaarden/ en /cookies/ pagina's. "
                "Markdown wordt ondersteund.",
                "classes": ("collapse",),
            },
        ),
        (
            "Checkout instellingen",
            {
                "fields": ("upsell_category",),
                "description": "Upsell-categorie bij checkout.",
            },
        ),
        (
            "Contact",
            {
                "fields": ("whatsapp_number",),
                "description": "WhatsApp nummer voor floating button (internationaal formaat).",
            },
        ),
        (
            "Social media",
            {
                "fields": ("social_feed_url",),
                "description": "Social media link voor footer icons.",
            },
        ),
        (
            "Aanbieding banner",
            {
                "fields": (
                    "announcement_active",
                    "announcement_text",
                    "announcement_url",
                    "announcement_expires",
                ),
                "description": "Toon een aanbieding of mededeling bovenaan de webshop.",
                "classes": ("collapse",),
            },
        ),
        (
            "Over ons",
            {
                "fields": (
                    "about_image",
                    "about_photo_caption",
                    "about_heading",
                    "about_text",
                    "about_link_url",
                    "about_link_text",
                ),
                "description": "Homepage sectie met foto en tekst.",
                "classes": ("collapse",),
            },
        ),
        (
            "Pakbon: Algemeen",
            {
                "fields": (
                    "packbon_logo",
                    "packbon_footer_text",
                    "packbon_company_block_text",
                    "packbon_show_prices",
                    "packbon_logo_groot",
                    "packbon_paper_size",
                ),
                "description": "Logo en teksten voor pakbon PDF.",
            },
        ),
        (
            "Pakbon: Kleuren (optioneel)",
            {
                "fields": (
                    "packbon_color_accent",
                    "packbon_color_accent_light",
                    "packbon_color_text_accent",
                    "packbon_color_background",
                    "packbon_color_background_light",
                    "packbon_color_background_dark",
                    "packbon_color_text",
                    "packbon_color_text_light",
                    "packbon_color_border",
                    "packbon_color_border_light",
                ),
                "description": "Leeg = gebruik UI kleuren hierboven.",
                "classes": ("collapse",),
            },
        ),
        (
            "Pakbon: Marges (mm)",
            {
                "fields": (
                    "packbon_margin_top",
                    "packbon_margin_bottom",
                    "packbon_margin_left",
                    "packbon_margin_right",
                ),
                "description": "Marges in millimeters.",
                "classes": ("collapse",),
            },
        ),
        (
            "Metadata",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    readonly_fields = (
        "created_at",
        "updated_at",
        "calculated_accent_light",
        "calculated_background",
        "calculated_background_light",
        "calculated_background_dark",
        "calculated_text_accent",
        "calculated_text",
        "calculated_text_light",
        "calculated_border",
        "calculated_border_light",
        "calculated_text_button",
        "calculated_button",
        "calculated_button_hover",
    )

    def _color_swatch(self, color: str) -> str:
        """Return HTML color swatch with hex value."""
        return format_html(
            '<span style="display:inline-block;width:20px;height:20px;'
            "background:{0};border:1px solid #ccc;vertical-align:middle;"
            'margin-right:8px;border-radius:3px;"></span>{0}',
            color,
        )

    def _get_palette(self, obj: BrandKit | None) -> dict[str, str]:
        """Get derived palette for object."""
        if obj and obj.color_accent:
            return derive_palette(obj.color_accent)
        return derive_palette("#c9a961")  # Default gold

    @admin.display(description="Berekend")
    def calculated_accent_light(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["accent_light"])

    @admin.display(description="Berekend")
    def calculated_background(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["background"])

    @admin.display(description="Berekend")
    def calculated_background_light(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["background_light"])

    @admin.display(description="Berekend")
    def calculated_background_dark(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["background_dark"])

    @admin.display(description="Berekend")
    def calculated_text_accent(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["text_accent"])

    @admin.display(description="Berekend")
    def calculated_text(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["text"])

    @admin.display(description="Berekend")
    def calculated_text_light(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["text_light"])

    @admin.display(description="Berekend")
    def calculated_border(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["border"])

    @admin.display(description="Berekend")
    def calculated_border_light(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["border_light"])

    @admin.display(description="Berekend")
    def calculated_text_button(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["text_button"])

    @admin.display(description="Berekend")
    def calculated_button(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["button"])

    @admin.display(description="Berekend")
    def calculated_button_hover(self, obj: BrandKit) -> str:
        palette = self._get_palette(obj)
        return self._color_swatch(palette["button_hover"])

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Disable "Add" button if tenant already has an instance."""
        try:
            tenant = getattr(request, "tenant", None)
            if tenant:
                return not BrandKit.objects.filter(tenant=tenant).exists()
            return not BrandKit.objects.exists()
        except Exception:
            # Table doesn't exist yet (migrations not run)
            return True

    def has_delete_permission(self, request: HttpRequest, obj: BrandKit | None = None) -> bool:
        """Disable delete to maintain singleton."""
        return False

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Redirect to edit view if tenant instance exists, otherwise create."""
        try:
            tenant = getattr(request, "tenant", None)
            qs = BrandKit.objects.filter(tenant=tenant) if tenant else BrandKit.objects.all()
            instance = qs.first()
            if instance is not None:
                from django.shortcuts import redirect
                from django.urls import reverse

                return redirect(reverse("admin:branding_brandkit_change", args=[instance.pk]))
        except Exception:
            # Table doesn't exist yet (migrations not run)
            pass
        return super().changelist_view(request, extra_context)

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:
        """Return empty perms dict to hide from admin index if feature flag is off."""
        from django.conf import settings

        if not getattr(settings, "BRANDKIT_ENABLED", False):
            return {}
        return super().get_model_perms(request)
