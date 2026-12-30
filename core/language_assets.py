"""Vaste static-inputnamen; collectstatic beheert de inhoudshashes."""

from __future__ import annotations

from pathlib import Path

from core.language_policy import SUPPORTED_LANGUAGES

GENERATED_LANGUAGE_ASSET_DIR = Path("/opt/madeflow-generated-static")
LANGUAGE_ASSET_PATHS = {language: f"i18n/{language}.js" for language in SUPPORTED_LANGUAGES}
