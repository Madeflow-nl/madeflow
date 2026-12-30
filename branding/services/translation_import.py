"""Gecontroleerde brandingcopy toepassen (COMMIT_39).

Typed adapter op de gedeelde kern `core/services/translation_import.py` voor
`BrandKitTranslation`. `about_text` gaat via het contract door `sanitize_html`; de
NL-velden en hun standaardwaarden blijven ongemoeid.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from branding.models import BrandKit, BrandKitTranslation
from core.models import Tenant
from core.services.translation_import import (
    ImportAdapter,
    ImportResult,
    TranslationImportItem,
    apply_translations,
)

BRANDING_ADAPTERS = {
    "brandkit": ImportAdapter(
        "brandkit",
        lambda tenant: BrandKit.objects.for_tenant(tenant),
        BrandKitTranslation,
        "brandkit",
    ),
}


def import_branding_translations(
    *,
    tenant: Tenant,
    actor: Any,
    items: Sequence[TranslationImportItem],
    dry_run: bool = True,
) -> ImportResult:
    """Pas brandingvertalingen toe; zie `apply_translations`."""
    return apply_translations(
        tenant=tenant, actor=actor, items=items, adapters=BRANDING_ADAPTERS, dry_run=dry_run
    )
