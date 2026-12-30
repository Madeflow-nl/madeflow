"""Releasecontrole zonder vrijstellingen voor workers of managementcommands."""

from __future__ import annotations

from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from core.language_assets import LANGUAGE_ASSET_PATHS


def require_language_assets(root: Path) -> None:
    for name in LANGUAGE_ASSET_PATHS.values():
        try:
            with (root / name).open("rb") as handle:
                if not handle.read(1):
                    raise OSError("leeg taalbestand")
        except OSError as error:
            raise ImproperlyConfigured(
                f"Taalassets ontbreken of zijn onleesbaar: {root / name}"
            ) from error
