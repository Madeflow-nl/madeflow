from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from branding.models import BrandKit
from branding.services.fonts import _safe_font
from core.models import Tenant

_PALETTE_FIELDS = (
    "color_accent",
    "color_accent_light",
    "color_text_accent",
    "color_background",
    "color_background_light",
    "color_background_dark",
    "color_text",
    "color_text_light",
    "color_border",
    "color_border_light",
    "color_button",
    "color_button_hover",
    "color_text_button",
    "color_success",
    "color_warning",
    "color_danger",
    "font_family",
    "font_family_heading",
    "font_family_ui",
)


class Command(BaseCommand):
    """Pas uitsluitend paletvelden toe op een expliciet gekozen tenant."""

    help = "Laad een BrandKit-palet (warm, neutral, cool) voor een expliciete tenant."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "palette",
            choices=["warm", "neutral", "cool"],
            help="Palette to load: warm, neutral, or cool",
        )
        parser.add_argument("--tenant-id", type=int, required=True, help="ID van de doeltenant.")

    def handle(self, *args: Any, **options: Any) -> None:
        palette = options["palette"]
        try:
            tenant = Tenant.objects.get(pk=options["tenant_id"])
        except Tenant.DoesNotExist as exc:
            raise CommandError("De opgegeven tenant bestaat niet.") from exc
        fields = self._read_palette(palette)
        try:
            with transaction.atomic():
                kit = BrandKit.objects.for_tenant(tenant).select_for_update().first()
                if kit is None:
                    kit = BrandKit(tenant=tenant)
                for name, value in fields.items():
                    setattr(kit, name, value)
                kit.font_preset = ""
                # Een verse rij voorkomt overschrijven vanuit de lees-cache.
                update_fields = [*_PALETTE_FIELDS, "font_preset", "updated_at"] if kit.pk else None
                kit.save(update_fields=update_fields)
                transaction.on_commit(lambda: cache.delete(f"brandkit:{tenant.pk}"))
        except ValidationError as exc:
            raise CommandError(
                "Het palet of de bestaande huisstijl bevat ongeldige waarden."
            ) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Palet '{palette}' geladen voor tenant {tenant.pk}. Accent: {kit.color_accent}."
            )
        )

    def _read_palette(self, palette: str) -> dict[str, str | None]:
        path = Path(settings.BASE_DIR) / "fixtures" / f"brandkit-{palette}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError("Het paletbestand ontbreekt of bevat ongeldige JSON.") from exc
        if not (
            isinstance(payload, list)
            and len(payload) == 1
            and isinstance(payload[0], dict)
            and payload[0].get("model") == "branding.brandkit"
            and isinstance(payload[0].get("fields"), dict)
        ):
            raise CommandError("Het paletbestand heeft een ongeldige structuur.")
        fields = payload[0]["fields"]
        result: dict[str, str | None] = {}
        for name in _PALETTE_FIELDS:
            if name not in fields or not (fields[name] is None or isinstance(fields[name], str)):
                raise CommandError("Het paletbestand mist een geldig paletveld.")
            value = fields[name]
            if name.startswith("font_"):
                if not isinstance(value, str) or not _safe_font(value, ""):
                    raise CommandError("Het palet bevat een onveilig lettertypeveld.")
                value = value.strip()
            result[name] = value
        return result
