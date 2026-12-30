"""De opmaak van "Recept printen" in de stijl van de andere prints (productowner 9 dec 2026, "1a").

Werkvel, pakbon en factuur nemen hun kleuren en logo uit de brandkit van de bakkerij
(``orders.pdf.shared.load_colors``, ``branding.services_packbon.get_packbon_logo``). Recept printen
is een afdruk van de pagina (``window.print``); het scherm krijgt dezelfde kleuren, het logo en de
bakkerijnaam mee in ``detail_config`` en de printstijl gebruikt ze. Alleen lezen.
"""

from __future__ import annotations

from typing import Any

from branding import services_packbon as pb
from branding.models import BrandKit
from core.logging import get_logger

logger = get_logger(__name__)


def afdruk_stijl(tenant: Any) -> dict[str, Any]:
    """Bakkerijnaam, logo-url en printkleuren zoals werkvel en pakbon ze gebruiken."""
    # audit: geen gebruikersactie - alleen lezen
    kit = BrandKit.load(tenant=tenant)
    logo = pb.get_packbon_logo(tenant)
    try:
        logo_url = logo.url if logo else ""
    except ValueError:
        logger.warning("Logo voor recept printen heeft geen url", exc_info=True)
        logo_url = ""
    return {
        # Zoals het werkvel (bereiding_v2: tenant.name), niet de naam uit de site-instellingen.
        "bakkerij": tenant.name,
        "logo": logo_url,
        "kleuren": {
            "accent": pb.packbon_color_accent(kit),
            "text_accent": pb.packbon_color_text_accent(kit),
            "text": pb.packbon_color_text(kit),
            "text_light": pb.packbon_color_text_light(kit),
            "border": pb.packbon_color_border(kit),
            "border_light": pb.packbon_color_border_light(kit),
        },
    }
