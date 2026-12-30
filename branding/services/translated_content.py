"""Brandingcopy (slogan, hero, "Over ons", tipkop) in de taal van de bezoeker (COMMIT_45).

Dunne adapter op de gedeelde leeskern: één query per huisstijl, nul in het Nederlands. De
vertaling wordt alleen in het geheugen op de instantie van dit request gezet
(`toon_op_instantie`); de cache van `BrandKit.load` bewaart een eigen kopie en blijft NL.
Kleuren, logo en instellingen worden nooit aangeraakt; een vertaalde instantie weigert
`save()`.
"""

from __future__ import annotations

from typing import Any

from branding.models import BrandKit, BrandKitTranslation
from core.models import Tenant
from core.services.translated_content import resolve_translations, toon_op_instantie


def toon_vertaalde_huisstijl(
    *, tenant: Tenant, language: str, brandkit: BrandKit, request: Any = None
) -> None:
    """Zet de vertaalde brandingteksten op `brandkit`, alleen voor weergave.

    Met `request` wordt het resultaat per request, tenant en taal hergebruikt, zodat view
    en contextprocessor samen één query doen.
    """
    # audit: geen gebruikersactie - leest alleen.
    if brandkit.tenant_id != tenant.pk:
        raise ValueError("Huisstijl hoort bij een andere tenant.")
    sleutel = (tenant.pk, language)
    memo = getattr(request, "_huisstijlteksten", None)
    if memo is not None and memo[0] == sleutel:
        toon_op_instantie(memo[1], "brandkit", brandkit)
        return
    texts = resolve_translations(
        tenant=tenant,
        language=language,
        kind="brandkit",
        sources=[brandkit],
        translation_model=BrandKitTranslation,
        relation="brandkit",
    )
    if request is not None:
        request._huisstijlteksten = (sleutel, texts)
    toon_op_instantie(texts, "brandkit", brandkit)
