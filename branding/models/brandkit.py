"""BrandKit: per-tenant branding/style + packbon-instellingen.

Bewust >400 regels: god-class waarvan body-split (fat-model-naar-service)
een aparte refactor-klasse is (zie PLAN_GODFILES_OPRUIMEN Buiten scope).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.cache import cache
from django.db import models
from django.utils.translation import gettext_lazy

from core.logging import get_logger
from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.validators import validate_uploaded_image, validate_uploaded_thanks_video

from ..model_choices import (
    FONT_PRESET_CHOICES,
    LABEL_SIER_CHOICES,
    PACKBON_PAPER_SIZE_CHOICES,
    PACKBON_SORT_DIRECTION_CHOICES,
    PACKBON_SORT_STRATEGY_CHOICES,
    hex_color_validator,
)
from .keurmerk import KeurmerkVelden
from .ontwerp import OntwerpVelden

logger = get_logger(__name__)

# Bakkersportret: vierkant, klein genoeg voor een rond fotootje van 64 px op retina.
PORTRET_MAAT = (400, 400)


# Standaard tweede welkomstregel van de bestelstart. Precies deze opgeslagen tekst is vaste
# platformtekst en volgt de paginataal (49T022); een eigen tekst van de bakker blijft letterlijk.
STANDAARD_WELKOM_REGEL2 = (
    "Kies hieronder je afhaallocatie en een dag, dan stellen we het assortiment voor je samen."
)


class BrandKit(KeurmerkVelden, OntwerpVelden, models.Model):
    """
    Branding and style settings per tenant.

    Each tenant has exactly one BrandKit (OneToOneField).
    Use ``BrandKit.load(tenant)`` to get or create.

    Single source of truth for:
    - UI branding: logo, tagline, colors, font
    - Packbon settings: print-logo, footer text, company block, show prices, margins
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="brandkit",
        help_text="Tenant waartoe deze BrandKit behoort.",
    )

    # UI Branding
    logo = models.ImageField(
        upload_to=tenant_upload_path("branding/logo/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Main logo for UI header (optional)",
    )
    favicon = models.ImageField(
        upload_to=tenant_upload_path("branding/favicon/"),
        blank=True,
        null=True,
        help_text="Auto-generated 96x96 PNG favicon (derived from logo)",
    )
    apple_touch_icon = models.ImageField(
        upload_to=tenant_upload_path("branding/favicon/"),
        blank=True,
        null=True,
        help_text="Auto-generated 180x180 PNG apple-touch-icon (derived from logo)",
    )
    hero_image = models.ImageField(
        upload_to=tenant_upload_path("branding/hero/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Hero achtergrondafbeelding voor de homepage",
    )
    app_title = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text='Titel die in de backoffice header/branding verschijnt (sidebar en browser tab). Fallback: de naam van de bakkerij, anders "MadeFlow"',
    )
    tagline = models.CharField(
        max_length=255,
        blank=True,
        default="Ambachtelijk bakkerijbeheer",
        help_text='Tagline displayed in header (default: "Ambachtelijk bakkerijbeheer")',
    )
    hero_title = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Titel in de hero sectie. Laat leeg om de bakkerijnaam te gebruiken.",
    )
    show_logo_above_hero = models.BooleanField(
        default=True,
        help_text="Toon logo gecentreerd boven de hero sectie op de homepage",
    )

    # ===========================
    # K5 COLOR SYSTEM (A-P)
    # ===========================
    # Single source of truth for all colors.
    # See color schema doc for letter mapping.

    # Brand/Accent colors (A, B)
    # A: color_accent - always required (input from bakker)
    color_accent = models.CharField(
        max_length=7,
        default="#c9a961",
        validators=[hex_color_validator],
        help_text='"Brand" kleur - accent/highlight kleur',
    )
    # B: color_accent_light - nullable, derived from derive_palette() if empty
    color_accent_light = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text='"Brand" kleur light - hover states (leeg = automatisch berekend)',
    )

    # Website-thema: waar de hero-tekst staat.
    HERO_LAYOUT_OP_FOTO = "op_foto"
    HERO_LAYOUT_ONDER_FOTO = "onder_foto"
    HERO_LAYOUT_CHOICES = [
        (HERO_LAYOUT_OP_FOTO, gettext_lazy("Tekst op de foto")),
        (HERO_LAYOUT_ONDER_FOTO, gettext_lazy("Tekst onder de foto")),
    ]
    hero_layout = models.CharField(
        max_length=20,
        choices=HERO_LAYOUT_CHOICES,
        default=HERO_LAYOUT_OP_FOTO,
        help_text=(
            "Waar de titel op de homepage staat. Op de foto is het uitgangspunt; "
            "bij een lichte foto vallen witte letters weg en zet je hem eronder."
        ),
    )

    # Website-thema: warm en highlight. Nullable, leeg = afgeleid van het
    # accent door branding/services/theme.py. Staan los van de K5-ladder
    # (A-P), want alleen het website-thema gebruikt ze.
    theme_color_warm = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Warme kleur op de website: kickers, prijzen, links (leeg = automatisch berekend)",
    )
    theme_color_highlight = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Goudtoon op donkere vlakken van de website (leeg = automatisch berekend)",
    )

    # F: Text accent - nullable, derived from derive_palette() if empty
    color_text_accent = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text='"Brand" Tekst kleur - titels en accenten (leeg = automatisch berekend)',
    )

    # C: Background color - nullable, derived from derive_palette() if empty
    color_background = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Achtergrond kleur (C) - pagina achtergrond (leeg = automatisch berekend)",
    )

    # D, E: Background colors - nullable, derived from derive_palette() if empty
    color_background_light = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Achtergrond kleur licht - modals/dropdowns (leeg = automatisch berekend)",
    )
    color_background_dark = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Achtergrond kaarten/panels (leeg = automatisch berekend)",
    )

    # Webshop-scoped overrides - alleen de publieke webshop, niet backoffice/kassa
    shop_color_background = models.CharField(
        max_length=7,
        blank=True,
        default="",
        validators=[hex_color_validator],
        help_text="Webshop-pagina achtergrond; leeg = afgeleid uit accent.",
    )
    shop_color_tile = models.CharField(
        max_length=7,
        blank=True,
        default="",
        validators=[hex_color_validator],
        help_text="Webshop product-tile; leeg = afgeleid.",
    )

    # G: Text color - nullable, derived from derive_palette() if empty
    color_text = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Tekstkleur (G) - gewone tekst (body) (leeg = automatisch berekend)",
    )

    # H: Text color light - nullable, derived from derive_palette() if empty
    color_text_light = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Tekstkleur licht - subtitels, hints (leeg = automatisch berekend)",
    )

    # I, J: Border colors - nullable, derived from derive_palette() if empty
    color_border = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Randkleur (I) (leeg = automatisch berekend)",
    )
    color_border_light = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Randkleur licht (J) (leeg = automatisch berekend)",
    )

    # N, O, P: Button colors - nullable, derived from derive_palette() if empty
    color_text_button = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Tekstkleur button (leeg = automatisch berekend)",
    )
    color_button = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Kleur button (leeg = automatisch berekend)",
    )
    color_button_hover = models.CharField(
        max_length=7,
        blank=True,
        null=True,
        validators=[hex_color_validator],
        help_text="Kleur button hover (leeg = automatisch berekend)",
    )

    # K, L, M: Status colors - NOT nullable, always from model (platformbreed vast)
    color_success = models.CharField(
        max_length=7,
        default="#6b8e5a",
        validators=[hex_color_validator],
        help_text="Succes kleur (K)",
    )
    color_warning = models.CharField(
        max_length=7,
        default="#d4a574",
        validators=[hex_color_validator],
        help_text="Waarschuwing kleur (L)",
    )
    color_danger = models.CharField(
        max_length=7,
        default="#c17a6b",
        validators=[hex_color_validator],
        help_text="Fout kleur (M)",
    )

    # Typography
    font_family = models.CharField(
        max_length=255,
        blank=True,
        default='-apple-system, BlinkMacSystemFont, "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif',
        help_text="Font family for body text (CSS font-family value)",
    )
    font_family_heading = models.CharField(
        max_length=255,
        blank=True,
        default="Georgia, 'Times New Roman', serif",
        help_text="Font family for headings (CSS font-family value)",
    )
    font_family_ui = models.CharField(
        max_length=255,
        default='-apple-system, BlinkMacSystemFont, "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif',
        help_text="Font family for UI elements: buttons, labels, navigation, prices, form fields (CSS font-family value)",
    )

    # Font Preset (presets with Google Fonts URLs)
    font_preset = models.CharField(
        max_length=20,
        choices=FONT_PRESET_CHOICES,
        blank=True,
        default="",
        help_text="Font preset. Leeg = gebruik losse font_family velden als fallback.",
    )

    # ===========================
    # LEGAL PAGES
    # ===========================

    legal_privacy = models.TextField(
        blank=True,
        default="",
        help_text="Privacyverklaring (markdown). Laat leeg voor standaard tekst.",
    )
    legal_terms = models.TextField(
        blank=True,
        default="",
        help_text="Algemene voorwaarden (markdown). Laat leeg voor standaard tekst.",
    )
    legal_cookies = models.TextField(
        blank=True,
        default="",
        help_text="Cookiebeleid (markdown). Laat leeg voor standaard tekst.",
    )

    # ===========================
    # CHECKOUT SETTINGS
    # ===========================

    upsell_category = models.ForeignKey(
        "products.ProductCategory",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Categorie voor upsell-producten bij checkout (max 3 getoond).",
    )

    # Contact
    whatsapp_number = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="WhatsApp nummer in internationaal formaat zonder + (bijv. 31612345678)",
    )
    # De bakker zelf: portret en naam bij de hulp bij zoeken en de tip van de
    # bakker (docs/features/winkelweergave.md).
    bakker_naam = models.CharField(
        max_length=60,
        blank=True,
        default="",
        help_text="Naam van de bakker, bijv. 'Sanne'.",
    )
    bakker_portret = models.ImageField(
        upload_to=tenant_upload_path("branding/bakker/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Vierkant portret van de bakker (wordt vierkant bijgesneden).",
    )
    tip_aan = models.BooleanField(
        default=False,
        help_text="Toon de tip van de bakker bij producten met een tip (productvenster en bevestiging).",
    )
    tip_kop = models.CharField(
        max_length=60,
        blank=True,
        default="Tip van de bakker",
        help_text="Kop boven de tip; leeg = 'Tip van de bakker'.",
    )
    # Welkomstscherm (docs/features/account-aanmaken.md); leeg = standaardzin uit
    # accounts/services/welkom_teksten.py.
    welkom_intro = models.CharField(
        max_length=300, blank=True, default="", help_text="Introzin na 'Mijn naam is (naam).'"
    )
    welkom_bestel_uitleg = models.CharField(
        max_length=300, blank=True, default="", help_text="Uitleg bij stap 1 'Bestel van tevoren'."
    )
    maandbericht_tekst = models.CharField(
        max_length=300, blank=True, default="", help_text="Zin bij de keuze voor het maandbericht."
    )
    verkooppunten_intro = models.CharField(max_length=300, blank=True, default="")

    # ===========================
    # ABOUT PAGE
    # ===========================

    about_text = models.TextField(
        blank=True,
        default="",
        help_text="Tekst voor de 'Over ons' pagina. Laat leeg om de pagina te verbergen.",
    )
    about_image = models.ImageField(
        upload_to=tenant_upload_path("about/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Foto voor de linkerkaart in 'Over ons' sectie.",
    )
    about_photo_caption = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="Caption onder de foto (bijv. 'Sinds 1987').",
    )
    about_heading = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Heading voor de rechterkaart (bijv. 'Wij bakken brood zoals het hoort').",
    )
    about_link_url = models.URLField(
        blank=True,
        default="",
        help_text="Optionele link voor 'Meer over onze werkwijze' knop.",
    )
    about_link_text = models.CharField(
        max_length=60,
        blank=True,
        default="Meer over onze werkwijze",
        help_text="Tekst voor de link knop.",
    )

    # ===========================
    # ORDER LANDING PAGE
    # ===========================

    welcome_image = models.ImageField(
        upload_to=tenant_upload_path("branding/welcome/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Persoonlijke foto bij de bestelstart. Fallback: about_image.",
    )

    order_welcome_line1 = models.CharField(
        max_length=200,
        blank=True,
        default="Fijn dat je bij ons bestelt!",
        help_text="Eerste regel welkomsttekst op de bestelpagina (cursief, groot).",
    )
    order_welcome_line2 = models.CharField(
        max_length=300,
        blank=True,
        default=STANDAARD_WELKOM_REGEL2,
        help_text="Tweede regel welkomsttekst op de bestelpagina (instructie).",
    )
    order_welcome_line3 = models.CharField(
        max_length=200,
        blank=True,
        default="Alles vers, alles met liefde gebakken.",
        help_text="Derde regel welkomsttekst op de bestelpagina (belofte, klein cursief).",
    )

    # ===========================
    # KASSA QR-BEDANKPAGINA
    # ===========================

    thanks_video = models.FileField(
        upload_to=tenant_upload_path("branding/thanks/"),
        validators=[validate_uploaded_thanks_video],
        blank=True,
        null=True,
        help_text="Kort bedank-filmpje of gifje op de QR-bedankpagina. Leeg = welkom-foto, anders logo.",
    )
    review_url = models.URLField(
        blank=True,
        default="",
        help_text="Link naar jullie reviewpagina (bv. Google). Leeg = geen review-knop.",
    )

    # ===========================
    # SOCIAL MEDIA
    # ===========================

    social_feed_url = models.URLField(
        blank=True,
        default="",
        help_text="Instagram profiel URL, Facebook pagina URL, of andere social media link (voor footer icons).",
    )

    # ===========================
    # ANNOUNCEMENT BANNER
    # ===========================

    announcement_text = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Tekst voor de aankondigingsbanner bovenaan de webshop.",
    )
    announcement_active = models.BooleanField(
        default=False,
        help_text="Toon de aankondigingsbanner.",
    )
    announcement_url = models.URLField(
        blank=True,
        default="",
        help_text="Optionele link. Tip: gebruik /bestellen/?product=ID om direct een product te openen.",
    )
    announcement_expires = models.DateField(
        null=True,
        blank=True,
        help_text="Banner verdwijnt automatisch na deze datum. Laat leeg voor geen einddatum.",
    )

    # Packbon Settings
    packbon_logo = models.ImageField(
        upload_to=tenant_upload_path("branding/packbon/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
        help_text="Logo for packbon/PDF (fallback to main logo if empty)",
    )
    packbon_footer_text = models.TextField(
        blank=True,
        help_text="Header text for packbon (e.g., SKAL certification, VAT notice). Falls back to BakerySettings.footer_right_text if empty.",
    )
    packbon_header_text_2 = models.TextField(
        blank=True,
        default="",
        help_text="Tweede regel koptekst rechtsboven op pakbon (bijv. BTW-vermelding). Regelbreuken worden overgenomen.",
    )
    packbon_company_block_text = models.TextField(
        blank=True,
        help_text="Company block text for packbon footer. Falls back to BakerySettings address if empty.",
    )
    packbon_show_prices = models.BooleanField(
        default=True, help_text="Show prices on packbon (default: True)"
    )
    packbon_logo_groot = models.BooleanField(
        default=False,
        help_text="Logo groot op een eigen rij bovenaan de pakbon (max. 30 mm hoog) in plaats van klein in de middenkolom.",
    )
    packbon_margin_top = models.IntegerField(
        default=20, help_text="Top margin for packbon in mm (default: 20)"
    )
    packbon_margin_bottom = models.IntegerField(
        default=20, help_text="Bottom margin for packbon in mm (default: 20)"
    )
    packbon_margin_left = models.IntegerField(
        default=15, help_text="Left margin for packbon in mm (default: 15)"
    )
    packbon_margin_right = models.IntegerField(
        default=15, help_text="Right margin for packbon in mm (default: 15)"
    )
    packbon_paper_size = models.CharField(
        max_length=3,
        choices=PACKBON_PAPER_SIZE_CHOICES,
        default="A5",
        help_text="Papierformaat voor pakbon/PDF (A5 of A4). Default: A5.",
    )
    label_sier = models.CharField(
        max_length=10,
        choices=LABEL_SIER_CHOICES,
        default="",
        blank=True,
        help_text="Versiering op het verzend- en retourlabel. Leeg: alleen logo en tekst.",
    )

    # === PAKBON COLORS (optional, fallback to UI colors) ===

    packbon_color_accent = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon accent kleur (leeg = gebruik color_accent)",
    )
    packbon_color_accent_light = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon accent kleur light (leeg = gebruik color_accent_light)",
    )
    packbon_color_text_accent = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon tekst accent kleur (leeg = gebruik color_text_accent)",
    )
    packbon_color_background = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon achtergrond kleur (leeg = gebruik color_background)",
    )
    packbon_color_background_light = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon achtergrond licht (leeg = gebruik color_background_light)",
    )
    packbon_color_background_dark = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon achtergrond donker (leeg = gebruik color_background_dark)",
    )
    packbon_color_text = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon tekstkleur (leeg = gebruik color_text)",
    )
    packbon_color_text_light = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon tekstkleur licht (leeg = gebruik color_text_light)",
    )
    packbon_color_border = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon randkleur (leeg = gebruik color_border)",
    )
    packbon_color_border_light = models.CharField(
        max_length=7,
        blank=True,
        validators=[hex_color_validator],
        help_text="Pakbon randkleur licht (leeg = gebruik color_border_light)",
    )

    # === PAKBON SORTERING ===
    packbon_sort_strategy = models.CharField(
        max_length=8,
        choices=PACKBON_SORT_STRATEGY_CHOICES,
        default="sku",
        help_text="Sorteer-strategie voor pakbon-regels (SKU, naam, of aantal besteld).",
    )
    packbon_sort_direction = models.CharField(
        max_length=4,
        choices=PACKBON_SORT_DIRECTION_CHOICES,
        default="asc",
        help_text="Oplopend of aflopend op de gekozen strategie.",
    )
    packbon_group_by_category = models.BooleanField(
        default=False,
        help_text="Groepeer pakbon-regels op productcategorie met sectie-headers en subtotalen.",
    )
    packbon_show_sort_info = models.BooleanField(
        default=True,
        help_text="Toon onderaan de pakbon op welke strategie er is gesorteerd.",
    )

    # === FACTUUR INSTELLINGEN ===
    invoice_payment_terms_days = models.PositiveIntegerField(
        default=14,
        help_text="Betalingstermijn in dagen (standaard 14).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "branding"
        verbose_name = "BrandKit"
        verbose_name_plural = "BrandKit"

    def __str__(self) -> str:
        return "BrandKit (Stijl instellingen)"

    # Pakbon color resolvers extracted to branding.services_packbon
    # (functions: packbon_color_accent(kit), etc.)

    # Field name to palette key mapping for derived colors
    _FIELD_TO_PALETTE_KEY: dict[str, str] = {
        "color_accent_light": "accent_light",
        "color_background": "background",
        "color_background_light": "background_light",
        "color_background_dark": "background_dark",
        "color_text_accent": "text_accent",
        "color_text": "text",
        "color_text_light": "text_light",
        "color_border": "border",
        "color_border_light": "border_light",
        "color_text_button": "text_button",
        "color_button": "button",
        "color_button_hover": "button_hover",
    }

    def get_effective_color(self, field_name: str) -> str:
        """
        Return override value if set, otherwise calculated value from derive_palette().

        Args:
            field_name: The model field name (e.g., "color_accent_light")

        Returns:
            Hex color string - either the override or the derived value
        """
        override: str | None = getattr(self, field_name, None)
        if override:
            return str(override)

        from ..services import derive_palette

        palette = derive_palette(self.color_accent)
        palette_key = self._FIELD_TO_PALETTE_KEY.get(field_name)
        if palette_key:
            return palette.get(palette_key, "#000000")
        return "#000000"

    @property
    def announcement_expired(self) -> bool:
        """Check if the announcement banner has expired."""
        return bool(self.announcement_expires and self.announcement_expires < date.today())

    def _logo_has_changed(self) -> bool:
        """Check if logo field has changed compared to the database.

        Returns:
            True if the logo was added, changed, or removed.
        """
        if not self.pk:
            return bool(self.logo)
        # tenant-unscoped: eigen pk self-diff bij save
        db_logo = BrandKit.objects.filter(pk=self.pk).values_list("logo", flat=True).first()
        current = self.logo.name if self.logo else ""
        return current != (db_logo or "")

    def _process_logo_on_upload(self) -> None:
        """Auto-process logo when a new image is uploaded.

        Resizes, optimizes, strips metadata. Also generates favicon
        (96x96) and apple-touch-icon (180x180) from the processed logo.

        Raises:
            ValidationError: If the file is invalid, too large, or a
                blocked format (e.g. SVG).
        """
        from ..logo_processing import generate_apple_touch_icon, generate_favicon, process_logo

        if not self.logo:
            return

        # Process the main logo first (validates, resizes to 512px, strips EXIF)
        processed = process_logo(self.logo)
        old_name = self.logo.name
        self.logo.save(processed.name, processed, save=False)
        logger.info(f"Logo processed: {old_name} -> {self.logo.name}")

        # Generate favicon variants from the processed (validated) logo
        from PIL import Image

        self.logo.seek(0)
        logo_image = Image.open(self.logo)
        logo_image.load()

        favicon_content = generate_favicon(logo_image)
        self.favicon.save(favicon_content.name, favicon_content, save=False)
        logger.info(f"Favicon generated: {self.favicon.name}")

        touch_icon_content = generate_apple_touch_icon(logo_image)
        self.apple_touch_icon.save(touch_icon_content.name, touch_icon_content, save=False)
        logger.info(f"Apple-touch-icon generated: {self.apple_touch_icon.name}")

    def _packbon_logo_has_changed(self) -> bool:
        """Check if packbon_logo field has changed compared to the database.

        Returns:
            True if the packbon_logo was added, changed, or removed.
        """
        if not self.pk:
            return bool(self.packbon_logo)
        # tenant-unscoped: eigen pk self-diff bij save
        db_logo = BrandKit.objects.filter(pk=self.pk).values_list("packbon_logo", flat=True).first()
        current = self.packbon_logo.name if self.packbon_logo else ""
        return current != (db_logo or "")

    def _process_packbon_logo_on_upload(self) -> None:
        """Auto-process packbon logo when a new image is uploaded.

        Same pipeline as main logo (resize, optimize, strip metadata).

        Raises:
            ValidationError: If the file is invalid, too large, or a
                blocked format (e.g. SVG).
        """
        from ..logo_processing import process_logo

        if not self.packbon_logo:
            return

        processed = process_logo(self.packbon_logo, name_prefix="packbon_logo")
        old_name = self.packbon_logo.name
        self.packbon_logo.save(processed.name, processed, save=False)
        logger.info(f"Packbon logo processed: {old_name} -> {self.packbon_logo.name}")

    def _hero_image_has_changed(self) -> bool:
        """Check if hero_image field has changed compared to the database.

        Returns:
            True if the hero_image was added, changed, or removed.
        """
        if not self.pk:
            return bool(self.hero_image)
        # tenant-unscoped: eigen pk self-diff bij save
        db_val = BrandKit.objects.filter(pk=self.pk).values_list("hero_image", flat=True).first()
        current = self.hero_image.name if self.hero_image else ""
        return current != (db_val or "")

    def _process_hero_image_on_upload(self) -> None:
        """Auto-process hero image when a new image is uploaded.

        Resizes to max 1920px, optimizes, strips metadata.

        Raises:
            ValidationError: If the file is invalid, too large, or a
                blocked format (e.g. SVG).
        """
        from ..logo_processing import process_hero_image

        if not self.hero_image:
            return

        processed = process_hero_image(self.hero_image)
        old_name = self.hero_image.name
        self.hero_image.save(processed.name, processed, save=False)
        logger.info(f"Hero image processed: {old_name} -> {self.hero_image.name}")

    def _welcome_image_has_changed(self) -> bool:
        """Check if welcome_image field has changed compared to the database.

        Returns:
            True if the welcome_image was added, changed, or removed.
        """
        if not self.pk:
            return bool(self.welcome_image)
        # tenant-unscoped: eigen pk self-diff bij save
        db_val = BrandKit.objects.filter(pk=self.pk).values_list("welcome_image", flat=True).first()
        current = self.welcome_image.name if self.welcome_image else ""
        return current != (db_val or "")

    def _portret_gewijzigd(self) -> bool:
        """Nieuw of ander portret dan in de database (alleen dan bijsnijden)."""
        if not self.pk:
            return True
        # tenant-unscoped: eigen pk self-diff bij save
        vorige = BrandKit.objects.filter(pk=self.pk).values_list("bakker_portret", flat=True)
        return bool(self.bakker_portret.name != (vorige.first() or ""))

    def _process_welcome_image_on_upload(self) -> None:
        """Auto-process welcome image when a new image is uploaded.

        Resizes to max 800px, strips EXIF, optimizes.

        Raises:
            ValidationError: If the file is invalid, too large, or a
                blocked format (e.g. SVG).
        """
        from ..logo_processing import process_welcome_image

        if not self.welcome_image:
            return

        processed = process_welcome_image(self.welcome_image)
        old_name = self.welcome_image.name
        self.welcome_image.save(processed.name, processed, save=False)
        logger.info(f"Welcome image processed: {old_name} -> {self.welcome_image.name}")

    def _validate_and_correct_contrast(self) -> None:
        """Validate and auto-correct K5 colors for WCAG AA compliance.

        Only applies corrections to override values that are explicitly set.
        If a field is None (using derive_palette fallback), no correction is needed
        because derive_palette already guarantees contrast compliance.
        """
        from ..services import derive_palette, validate_and_correct_k5_colors

        # Get effective values for validation (either override or derived)
        palette = derive_palette(self.color_accent)
        effective_background = self.color_background or palette["background"]
        effective_text = self.color_text or palette["text"]
        effective_text_accent = self.color_text_accent or palette["text_accent"]
        effective_button = self.color_button or palette["button"]

        corrections = validate_and_correct_k5_colors(
            accent=self.color_accent,
            background=effective_background,
            text=effective_text,
            text_accent=effective_text_accent,
            button=effective_button,
        )

        # Only apply corrections to fields that have override values set
        if self.color_text_accent is not None:
            self.color_text_accent = corrections["text_accent"]
        if self.color_text is not None:
            self.color_text = corrections["text"]
        if self.color_text_button is not None:
            self.color_text_button = corrections["button_text"]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Process logos, validate contrast, and invalidate tenant-scoped cache."""
        from core.translation_models import weiger_vertaalde_weergave

        # Een vertaalde weergave (COMMIT_45) mag nooit de NL-bron of de cache overschrijven.
        weiger_vertaalde_weergave(self)
        self.full_clean()
        if self._logo_has_changed():
            if self.logo:
                self._process_logo_on_upload()
            else:
                # Logo removed — clear derived favicon fields
                self.favicon = None
                self.apple_touch_icon = None
        if self._packbon_logo_has_changed() and self.packbon_logo:
            self._process_packbon_logo_on_upload()
        if self._hero_image_has_changed() and self.hero_image:
            self._process_hero_image_on_upload()
        if self._welcome_image_has_changed() and self.welcome_image:
            self._process_welcome_image_on_upload()
        portret_nieuw = bool(self.bakker_portret) and self._portret_gewijzigd()
        self._validate_and_correct_contrast()
        super().save(*args, **kwargs)
        # Net als Product: pas na de eerste save bijsnijden (het geuploade bestand
        # moet eerst op schijf staan), dan alleen het portret nog eens opslaan.
        if portret_nieuw:
            from products.services.image_processing import process_image_field

            if process_image_field(self, "bakker_portret", PORTRET_MAAT):
                super().save(update_fields=["bakker_portret"])
        if self.tenant_id:
            cache.delete(f"brandkit:{self.tenant_id}")

    @classmethod
    def load(cls, tenant: Any) -> BrandKit:
        """Get or create the BrandKit for *tenant* with caching.

        Args:
            tenant: ``Tenant`` instance.  Must not be ``None``.

        Raises:
            ValueError: If *tenant* is ``None``.
        """
        if tenant is None:
            raise ValueError("BrandKit.load() requires an explicit tenant argument.")

        cache_key = f"brandkit:{tenant.pk}"
        cached: BrandKit | None = cache.get(cache_key)
        if cached is not None:
            return cached

        instance, created = cls.objects.get_or_create(
            tenant=tenant,
            defaults={
                "app_title": "",
                "tagline": "Ambachtelijk bakkerijbeheer",
                "color_accent": "#c9a961",
                # Derived colors (B-J, N-P) default to None - will use derive_palette()
                "color_accent_light": None,
                "color_text_accent": None,
                "color_background": None,
                "color_background_light": None,
                "color_background_dark": None,
                "color_text": None,
                "color_text_light": None,
                "color_border": None,
                "color_border_light": None,
                "color_text_button": None,
                "color_button": None,
                "color_button_hover": None,
                # Status colors (K, L, M) always have values
                "color_success": "#6b8e5a",
                "color_warning": "#d4a574",
                "color_danger": "#c17a6b",
                "font_family": '-apple-system, BlinkMacSystemFont, "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif',
                "packbon_show_prices": True,
                "packbon_margin_top": 20,
                "packbon_margin_bottom": 20,
                "packbon_margin_left": 15,
                "packbon_margin_right": 15,
                "packbon_paper_size": "A5",
            },
        )
        cache.set(cache_key, instance, 86400)  # 24 hour TTL (invalidated on save)
        return instance
