"""Image-field handling helpers voor copy_tenant_content import.

Gesplitst uit _copy_tenant_import.py om dat hoofdbestand onder het
400-regel budget te houden. Bevat de field-lijsten per model en de
split_image_fields helper die de rec dict splitst zodat image paden
via een save-bypass route (bulk_create of filter().update()) naar de DB
kunnen.

Zie docs/features/copy-tenant-content.md sectie "Image fields:
save-bypass pattern" voor de achtergrond, en Notion bug
33d810d23115814ba852fa5c37106337 voor het oorspronkelijke probleem.
"""

from __future__ import annotations

from typing import Any

from core.management.commands.copy_tenant_content import _rewrite_image_path

# Image fields per 1:1 model dat tijdens import bypass-save behandeling
# nodig heeft (zie split_image_fields docstring voor waarom).
SHOWCASE_IMAGE_FIELDS: tuple[str, ...] = ("image",)
BRAND_KIT_IMAGE_FIELDS: tuple[str, ...] = (
    "logo",
    "favicon",
    "apple_touch_icon",
    "hero_image",
    "about_image",
    "welcome_image",
    "packbon_logo",
)
BAKERY_SETTINGS_IMAGE_FIELDS: tuple[str, ...] = ("logo",)


def split_image_fields(
    rec: dict[str, Any],
    image_field_names: tuple[str, ...],
    source_pk: int,
    target_pk: int,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Splits rec in (rec_zonder_images, image_paths_met_rewritten_pk).

    ShowcaseCard, BrandKit en BakerySettings hebben save() overrides die
    image-files fysiek proberen te openen voor processing (resize, EXIF
    strip, favicon generatie). Tijdens import van een snapshot bestaan
    die files nog niet op disk - die komen pas via een latere rsync
    stap. Om crashes te voorkomen worden image fields uit de rec dict
    getrokken voor _set_simple_fields, en daarna via een bypass-path
    (``Model.objects.filter(pk=X).update()`` voor bestaande objecten of
    ``bulk_create`` voor nieuwe) naar de DB geschreven. Die twee routes
    slaan save() en alle validators over.

    Zie Notion bug 33d810d23115814ba852fa5c37106337 en
    docs/features/copy-tenant-content.md voor de achtergrond.
    """
    clean_rec = {k: v for k, v in rec.items() if k not in image_field_names}
    image_paths: dict[str, str] = {}
    for field_name in image_field_names:
        val = rec.get(field_name)
        if val:
            image_paths[field_name] = _rewrite_image_path(val, source_pk, target_pk)
    return clean_rec, image_paths
