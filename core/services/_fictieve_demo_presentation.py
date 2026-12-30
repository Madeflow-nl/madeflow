"""Demopresentatie in de huisstijl van MadeFlow.

Naam, logo, kleuren en foto's komen uit het pakket zelf (``static/``); ontbreekt daar een
bestand, dan valt de demo terug op een lokaal gegenereerd geometrisch beeld. De teksten
blijven zeggen dat alles fictief is.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile

from branding.models import BrandKit, ShowcaseCard
from core.management.commands._seed_demo_images import synthetic_image
from core.models import Tenant
from core.services._fictieve_demo_catalog import DemoCatalog

# audit: geen gebruikersactie - interne datasethelper; orchestrator logt de volledige vulling.

#: Merkkleuren uit static/landing/css/brand.css (Amulet verdiept, Amulet, Lunar Green, Spring Wood).
_ACCENT = "#526D48"
_ACCENT_LICHT = "#89A47F"
_KNOP_HOVER = "#444C42"
_INKT = "#2E332C"
_ACHTERGROND = "#F6F3EC"

_LOGO = "landing/img/madeflow-logo-horizontal.png"
_HERO = "img/defaults/location-shop.jpg"
_PRODUCTFOTOS = (
    "img/styleguide/zondagsbrood.webp",
    "img/gifts/broodje-gouden-strik.webp",
    "img/styleguide/baguette.webp",
)


def _beeld(pad: str, naam: str, maat: tuple[int, int]) -> ContentFile[bytes]:
    """Een beeld uit het pakket, of een geometrische vervanger als het bestand ontbreekt."""
    bron = Path(settings.BASE_DIR) / "static" / pad
    if bron.is_file():
        return ContentFile(bron.read_bytes(), name=f"{naam}{bron.suffix}")
    return synthetic_image(naam, maat)


def _seed_presentation(tenant: Tenant, catalog: DemoCatalog) -> None:
    _seed_company(tenant)
    kit = BrandKit(
        tenant=tenant,
        app_title="MadeFlow (DEMO)",
        tagline="Een lokale demonstratie met fictieve gegevens",
        hero_title="Welkom bij de demo van MadeFlow",
        about_heading="Een bakkerij om de software te verkennen",
        about_text="Deze bakkerij is fictief. Producten, recepten, klanten en bestellingen zijn voorbeeldgegevens.",
        about_photo_caption="Voorbeeldbeeld",
        order_welcome_line1="Bekijk het fictieve voorbeeldassortiment.",
        order_welcome_line2="Deze lokale demo verwerkt geen echte bestellingen.",
        order_welcome_line3="Alle namen en gegevens zijn voorbeelden.",
        packbon_footer_text="DEMO: fictieve gegevens, niet leveren of betalen.",
        packbon_company_block_text="MadeFlow (DEMO)\nFictieve locatie, geen bezoekadres",
        color_accent=_ACCENT,
        color_accent_light=_ACCENT_LICHT,
        color_button=_ACCENT,
        color_button_hover=_KNOP_HOVER,
        color_text_button="#FFFFFF",
        color_text=_INKT,
        color_background=_ACHTERGROND,
        shop_color_background=_ACHTERGROND,
        font_preset="warm",
    )
    kit.logo = _beeld(_LOGO, "fictief-logo", (512, 512))
    kit.hero_image = _beeld(_HERO, "fictief-hero", (1200, 600))
    kit.save()
    ShowcaseCard.objects.create(
        tenant=tenant,
        image=synthetic_image("fictief-showcase", (800, 600)),
        caption="Fictieve voorbeeldbakkerij",
        signature="Demonstratie",
        quote="Verken hoe assortiment, bestellingen en productie samenwerken met deze fictieve gegevens.",
    )
    for index, product in enumerate(catalog.products):
        product.image = _beeld(
            _PRODUCTFOTOS[index % len(_PRODUCTFOTOS)], f"fictief-product-{product.sku}", (800, 800)
        )
        product.save(update_fields=["image"])


def _seed_company(tenant: Tenant) -> None:
    values = {
        "name": "MadeFlow (DEMO)",
        "company_name": "MadeFlow (DEMO)",
        "company_address": "Fictieve locatie, geen bezoekadres",
        "company_postcode": "DEMO",
        "company_city": "Voorbeeldstad",
        "kvk_number": "DEMO-KVK",
        "btw_number": "DEMO-BTW",
        "iban": "DEMO-GEEN-REKENING",
        "bank_account_name": "Fictief voorbeeld, niet betalen",
        "order_prefix": "DEMO",
        "invoice_prefix": "DEMO",
        "credit_note_prefix": "DEMOCN",
        "legal_terms_content": "Demonstratiepagina met fictieve gegevens. Hier worden geen echte bestellingen aangenomen.",
        "legal_privacy_content": "Demonstratiepagina. Gebruik uitsluitend fictieve gegevens in deze lokale omgeving.",
        "legal_cookies_content": "Demonstratiepagina. Deze tekst is een voorbeeld en geen beleid voor een publieke winkel.",
    }
    for field, value in values.items():
        setattr(tenant, field, value)
    tenant.save(update_fields=list(values))
