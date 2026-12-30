"""Tests voor de FactuurUploadSerializer (de bestandsdeur van de inkoopfactuur)."""

from __future__ import annotations

from django.core.files.uploadedfile import SimpleUploadedFile

from core.test_base import MadeFlowTestCase
from core.tests_upload_fixtures import upload_jpeg
from sourcing.serializers import MAX_UPLOAD_BYTES, FactuurUploadSerializer


class FactuurUploadSerializerTests(MadeFlowTestCase):
    def test_foto_wordt_geaccepteerd(self) -> None:
        serializer = FactuurUploadSerializer(data={"bestand": upload_jpeg("factuur.jpg")})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_ander_bestandstype_wordt_geweigerd(self) -> None:
        bestand = SimpleUploadedFile("factuur.txt", b"hoi", content_type="text/plain")

        serializer = FactuurUploadSerializer(data={"bestand": bestand})

        self.assertFalse(serializer.is_valid())

    def test_te_groot_bestand_wordt_geweigerd(self) -> None:
        bestand = upload_jpeg("factuur.jpg")
        bestand.size = MAX_UPLOAD_BYTES + 1

        serializer = FactuurUploadSerializer(data={"bestand": bestand})

        self.assertFalse(serializer.is_valid())

    def test_extensie_alleen_is_niet_genoeg(self) -> None:
        """Magic bytes tellen: een tekstbestand met .jpg erachter komt er niet door."""
        bestand = SimpleUploadedFile("factuur.jpg", b"geen echte jpg", content_type="image/jpeg")

        serializer = FactuurUploadSerializer(data={"bestand": bestand})

        self.assertFalse(serializer.is_valid())
