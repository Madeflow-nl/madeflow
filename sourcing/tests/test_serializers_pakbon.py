"""Tests voor de PakbonUploadSerializer (sourcing C4b)."""

from __future__ import annotations

from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile

from core.test_base import MadeFlowTestCase
from core.tests_upload_fixtures import upload_jpeg
from sourcing.serializers import (
    MAX_UPLOAD_BYTES,
    PakbonUploadSerializer,
    RegelBioSerializer,
    RegelCorrectieSerializer,
    RegelInhoudSerializer,
    RegelKoppelSerializer,
    RegelSoortSerializer,
)


class PakbonUploadSerializerTests(MadeFlowTestCase):
    def test_accepts_jpg(self) -> None:
        foto = upload_jpeg("pakbon.jpg")
        serializer = PakbonUploadSerializer(data={"foto": foto})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_accepts_pdf(self) -> None:
        pdf = SimpleUploadedFile("pakbon.pdf", b"%PDF-1.4", content_type="application/pdf")
        serializer = PakbonUploadSerializer(data={"foto": pdf})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_rejects_unsupported_extension(self) -> None:
        bad = SimpleUploadedFile("pakbon.txt", b"hi", content_type="text/plain")
        serializer = PakbonUploadSerializer(data={"foto": bad})

        self.assertFalse(serializer.is_valid())

    def test_rejects_too_large(self) -> None:
        big = SimpleUploadedFile("pakbon.jpg", b"x", content_type="image/jpeg")
        big.size = MAX_UPLOAD_BYTES + 1  # zonder echt 25 MB te alloceren
        serializer = PakbonUploadSerializer(data={"foto": big})

        self.assertFalse(serializer.is_valid())


class RegelKoppelSerializerTests(MadeFlowTestCase):
    def test_accepts_ingredient_id(self) -> None:
        serializer = RegelKoppelSerializer(data={"ingredient_id": 5})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_rejects_missing_ingredient_id(self) -> None:
        serializer = RegelKoppelSerializer(data={})

        self.assertFalse(serializer.is_valid())


class RegelInhoudSerializerTests(MadeFlowTestCase):
    def test_accepts_gewichtseenheid_met_getal(self) -> None:
        serializer = RegelInhoudSerializer(data={"inhoud_per_stuk": "25", "inhoud_eenheid": "kg"})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_accepts_puur_stuks_leeg(self) -> None:
        """Leeg = puur-stuks (geen gewicht); mag, met of zonder prijs."""
        serializer = RegelInhoudSerializer(data={"inkoopprijs": "12.50", "prijs_soort": "per_stuk"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data.get("inhoud_per_stuk"))

    def test_prijs_incl_btw_default_excl(self) -> None:
        """Geen btw-keuze -> default excl (False); een pakbon is doorgaans excl."""
        serializer = RegelInhoudSerializer(data={"inhoud_eenheid": "doos"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertFalse(serializer.validated_data["prijs_incl_btw"])

    def test_prijs_incl_btw_accepts_incl(self) -> None:
        """De bakker kan 'incl. btw' zetten (wijsneus-leverancier)."""
        serializer = RegelInhoudSerializer(data={"inhoud_eenheid": "doos", "prijs_incl_btw": True})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertTrue(serializer.validated_data["prijs_incl_btw"])

    def test_accepts_niet_massa_eenheid_zonder_getal(self) -> None:
        """Een niet-massa eenheid (stuks/doos) is geen gewichtseenheid -> geen getal vereist."""
        serializer = RegelInhoudSerializer(data={"inhoud_eenheid": "doos"})

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_rejects_gewichtseenheid_zonder_getal(self) -> None:
        """kg gekozen zonder inhoud-per-stuk -> nette 400 op inhoud_per_stuk (cross-field)."""
        serializer = RegelInhoudSerializer(data={"inhoud_eenheid": "kg"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("inhoud_per_stuk", serializer.errors)

    def test_rejects_negatieve_inhoud(self) -> None:
        serializer = RegelInhoudSerializer(data={"inhoud_per_stuk": "-1", "inhoud_eenheid": "kg"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("inhoud_per_stuk", serializer.errors)

    def test_rejects_negatieve_prijs(self) -> None:
        serializer = RegelInhoudSerializer(data={"inkoopprijs": "-5"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("inkoopprijs", serializer.errors)

    def test_rejects_onbekende_prijs_soort(self) -> None:
        serializer = RegelInhoudSerializer(data={"inkoopprijs": "5", "prijs_soort": "per_doos"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("prijs_soort", serializer.errors)

    def test_accepts_per_colli_als_prijs_soort(self) -> None:
        # Roomboter 82,88 per doos van 10 kg: dat is per colli, niet per kg of per stuk.
        serializer = RegelInhoudSerializer(
            data={"inkoopprijs": "82.88", "prijs_soort": "per_colli"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_accepts_stuks_per_colli(self) -> None:
        serializer = RegelInhoudSerializer(data={"stuks_per_colli": "6", "inhoud_per_stuk": "1"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["stuks_per_colli"], Decimal("6"))

    def test_stuks_per_colli_leeg_is_toegestaan(self) -> None:
        serializer = RegelInhoudSerializer(data={"inhoud_per_stuk": "25", "inhoud_eenheid": "kg"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data["stuks_per_colli"])

    def test_rejects_stuks_per_colli_nul_of_negatief(self) -> None:
        # Een 0 zou de levering stil op nul netto zetten.
        for waarde in ("0", "-1"):
            serializer = RegelInhoudSerializer(data={"stuks_per_colli": waarde})

            self.assertFalse(serializer.is_valid())
            self.assertIn("stuks_per_colli", serializer.errors)


class RegelSoortSerializerTests(MadeFlowTestCase):
    def test_accepts_de_vier_soorten(self) -> None:
        for soort in ("product", "kosten", "emballage", "niet_geleverd"):
            serializer = RegelSoortSerializer(data={"regel_soort": soort})

            self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_rejects_onbekende_soort(self) -> None:
        serializer = RegelSoortSerializer(data={"regel_soort": "statiegeld"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("regel_soort", serializer.errors)

    def test_rejects_leeg(self) -> None:
        # Leeg is geen keuze: dan blijft de regel wat hij was.
        serializer = RegelSoortSerializer(data={})

        self.assertFalse(serializer.is_valid())


class RegelBioSerializerTests(MadeFlowTestCase):
    def test_accepts_true_and_false(self) -> None:
        for waarde in (True, False):
            serializer = RegelBioSerializer(data={"is_organic": waarde})
            self.assertTrue(serializer.is_valid(), serializer.errors)
            self.assertEqual(serializer.validated_data["is_organic"], waarde)

    def test_rejects_missing(self) -> None:
        serializer = RegelBioSerializer(data={})

        self.assertFalse(serializer.is_valid())
        self.assertIn("is_organic", serializer.errors)


class RegelCorrectieSerializerTests(MadeFlowTestCase):
    def test_accepts_correctie(self) -> None:
        serializer = RegelCorrectieSerializer(
            data={"ruwe_naam": "Tarwebloem BIO 25kg", "hoeveelheid": "12", "eenheid": "stuks"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["ruwe_naam"], "Tarwebloem BIO 25kg")

    def test_rejects_lege_naam(self) -> None:
        serializer = RegelCorrectieSerializer(
            data={"ruwe_naam": "  ", "hoeveelheid": "12", "eenheid": "stuks"}
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("ruwe_naam", serializer.errors)

    def test_rejects_negatieve_hoeveelheid(self) -> None:
        serializer = RegelCorrectieSerializer(
            data={"ruwe_naam": "Tarwebloem", "hoeveelheid": "-1", "eenheid": "stuks"}
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("hoeveelheid", serializer.errors)
