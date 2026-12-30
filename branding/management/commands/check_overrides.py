"""
Management command to check BrandKit color overrides.

Prints all BrandKit fields that have an override value (not None),
comparing them to the calculated values from derive_palette().
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from branding.models import BrandKit
from branding.services import derive_palette
from core.models import Tenant


class Command(BaseCommand):
    """Check which BrandKit color fields have override values."""

    help = "Print BrandKit color fields with override values vs calculated values"

    # Fields that can be overridden (nullable derived fields)
    OVERRIDE_FIELDS = [
        "color_accent_light",
        "color_background",
        "color_background_light",
        "color_background_dark",
        "color_text_accent",
        "color_text",
        "color_text_light",
        "color_border",
        "color_border_light",
        "color_text_button",
        "color_button",
        "color_button_hover",
    ]

    def handle(self, *args: object, **options: object) -> None:
        """Execute the command."""
        tenant = Tenant.objects.first()
        if tenant is None:
            self.stdout.write(self.style.ERROR("No Tenant found."))
            return
        try:
            brandkit = BrandKit.load(tenant)
        except BrandKit.DoesNotExist:
            self.stdout.write(self.style.ERROR("No BrandKit instance found."))
            return

        accent = brandkit.color_accent
        palette = derive_palette(accent)

        self.stdout.write(f"\nBrandKit accent color: {accent}")
        self.stdout.write("=" * 70)
        self.stdout.write(f"{'Field':<25} {'Override':<12} {'Calculated':<12} {'Different'}")
        self.stdout.write("-" * 70)

        overrides_count = 0

        for field_name in self.OVERRIDE_FIELDS:
            override_value = getattr(brandkit, field_name, None)
            palette_key = field_name.replace("color_", "")
            calculated_value = palette.get(palette_key, "N/A")

            if override_value:
                overrides_count += 1
                is_different = override_value.lower() != calculated_value.lower()
                diff_marker = "YES" if is_different else "no"
                style = self.style.WARNING if is_different else self.style.SUCCESS
                self.stdout.write(
                    style(
                        f"{field_name:<25} {override_value:<12} {calculated_value:<12} {diff_marker}"
                    )
                )
            else:
                self.stdout.write(f"{field_name:<25} {'(none)':<12} {calculated_value:<12} -")

        self.stdout.write("-" * 70)
        self.stdout.write(f"\nTotal overrides: {overrides_count} / {len(self.OVERRIDE_FIELDS)}")

        if overrides_count == 0:
            self.stdout.write(
                self.style.SUCCESS(
                    "\nAll derived colors are using calculated values from derive_palette()."
                )
            )
        else:
            self.stdout.write(
                self.style.NOTICE(f"\n{overrides_count} field(s) have manual overrides.")
            )
