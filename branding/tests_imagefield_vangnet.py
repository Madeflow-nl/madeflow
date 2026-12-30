"""B4b-regressie: het ImageField-vangnet mag alleen VERSE uploads raken.

De koude blik ving twee bugs in de eerste B4b-versie: `full_clean()` her-valideerde
reeds opgeslagen bestanden, waardoor (1) een ontbrekend bestand (feature-server met
niet-gesyncte media) een tekst-only branding-save liet crashen en (2) een legacy-
formaat een ongerelateerde save blokkeerde. De fix (`core/validators._validate_upload`)
slaat committed FieldFiles over. Deze tests borgen dat, plus dat een verse kwaadaardige
upload nog steeds sneuvelt.
"""

from __future__ import annotations

import os
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from branding.models import BrandKit
from core.models import Tenant
from core.tests_upload_fixtures import PNG_BYTES

_EXE = b"MZ\x90\x00" + b"\x00" * 64


@override_settings(BRANDKIT_ENABLED=True, MEDIA_ROOT=tempfile.mkdtemp())
class ImageFieldVangnetTests(TestCase):
    def setUp(self) -> None:
        self.brandkit = BrandKit.load(Tenant.load())

    def test_stored_missing_file_does_not_block_save(self) -> None:
        """Finding 1: opgeslagen logo waarvan het bestand ontbreekt mag full_clean niet laten crashen."""
        self.brandkit.logo.save("logo.png", ContentFile(PNG_BYTES), save=True)
        os.remove(self.brandkit.logo.path)  # simuleer niet-gesyncte media
        self.brandkit.tagline = "Verse broodjes"  # ongerelateerde wijziging
        # Mag NIET raisen (committed file wordt overgeslagen), geen FileNotFoundError.
        self.brandkit.full_clean()

    def test_fresh_malicious_upload_still_rejected(self) -> None:
        """De vangnet-kern: een verse kwaadaardige upload op het veld sneuvelt wel."""
        self.brandkit.logo = SimpleUploadedFile("logo.png", _EXE)
        with self.assertRaises(ValidationError) as ctx:
            self.brandkit.full_clean()
        self.assertIn("logo", ctx.exception.message_dict)

    def test_fresh_valid_upload_passes(self) -> None:
        self.brandkit.logo = SimpleUploadedFile("logo.png", PNG_BYTES)
        self.brandkit.full_clean()  # geen exception
