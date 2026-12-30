"""Tests voor de beeldvoorbewerking van de pakbonlezing.

Alle testbeelden worden hier met Pillow gemaakt: geen echte bonnen in de repo. Wat gemeten
wordt is de stand (rechtop/staand), de lange zijde, het uitvoerformaat en het fail-closed
gedrag bij een bestand dat geen beeld is.
"""

from __future__ import annotations

import io
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from core.test_base import MadeFlowTestCase
from core.tests_image_pixel_limit import _png_claiming
from recipes.services.recipe_import.ingest import IngestError
from sourcing.services.pakbon_beeld import EXIF_ORIENTATION_TAG, voorbewerk

MAX = 1568


def _schrijf(pad: Path, breedte: int, hoogte: int, *, orientatie: int | None = None) -> Path:
    """Een JPEG met een herkenbare kleurhelft links, optioneel met EXIF-orientatie."""
    img = Image.new("RGB", (breedte, hoogte), "white")
    for x in range(breedte // 2):
        for y in range(0, hoogte, max(1, hoogte // 20)):
            img.putpixel((x, y), (0, 0, 0))
    exif = img.getexif()
    if orientatie is not None:
        exif[EXIF_ORIENTATION_TAG] = orientatie
        img.save(pad, format="JPEG", exif=exif)
    else:
        img.save(pad, format="JPEG")
    return pad


def _afmeting(raw: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(raw)) as img:
        return img.width, img.height


class VoorbewerkTests(MadeFlowTestCase):
    def test_exif_orientatie_zes_komt_rechtop_uit_de_voorbewerking(self) -> None:
        # Orientatie 6 = "draai 90 graden met de klok mee om te tonen": de iPhone-liggend-vlag.
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 800, 600, orientatie=6)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw), (600, 800))
        with Image.open(io.BytesIO(raw)) as uit:
            # De rotatie zit in de pixels, dus de vlag mag niet blijven staan.
            self.assertNotIn(EXIF_ORIENTATION_TAG, uit.getexif())

    def test_liggend_zonder_exif_wordt_staand_gezet(self) -> None:
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 800, 600)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw), (600, 800))

    def test_staand_zonder_exif_blijft_staand(self) -> None:
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 600, 800)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw), (600, 800))

    def test_orientatie_een_telt_als_geen_vlag_en_wordt_dus_staand_gezet(self) -> None:
        # Vlag 1 betekent "zoals opgeslagen", dus het toestel zegt niets over de stand;
        # dan geldt dezelfde regel als zonder vlag (zoals image_processing.py het ook leest).
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 800, 600, orientatie=1)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw), (600, 800))

    def test_liggend_met_echte_orientatievlag_blijft_zoals_exif_het_zette(self) -> None:
        # Vlag 3 = 180 graden: stap 1 heeft het beeld gezet, dus liggend is dan een bewuste
        # stand en stap 2 laat hem staan.
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 800, 600, orientatie=3)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw), (800, 600))

    def test_groter_dan_de_limiet_schaalt_tot_precies_de_limiet(self) -> None:
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 3024, 4032)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        breedte, hoogte = _afmeting(raw)
        self.assertEqual(hoogte, MAX)
        self.assertEqual(breedte, round(3024 * MAX / 4032))

    def test_kleiner_dan_de_limiet_blijft_ongewijzigd(self) -> None:
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 600, 900)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw), (600, 900))

    def test_uitvoer_is_jpeg_en_ruim_onder_de_vijf_megabyte(self) -> None:
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 4032, 3024)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        with Image.open(io.BytesIO(raw)) as uit:
            self.assertEqual(uit.format, "JPEG")
        self.assertLess(len(raw), 5 * 1024 * 1024)

    def test_extreem_beeld_schaalt_netjes(self) -> None:
        # 20000 px lange zijde: draft + resize, geen geheugenexplosie en geen crash.
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 1000, 20000)

            raw = voorbewerk(pad, max_lange_zijde=MAX)

        self.assertEqual(_afmeting(raw)[1], MAX)

    def test_origineel_op_schijf_blijft_ongemoeid(self) -> None:
        # De foto is het SKAL-bewijsstuk: de voorbewerking mag hem nooit overschrijven.
        with TemporaryDirectory() as tmp:
            pad = _schrijf(Path(tmp) / "bon.jpg", 3024, 4032)
            voor = pad.read_bytes()

            voorbewerk(pad, max_lange_zijde=MAX)

            self.assertEqual(voor, pad.read_bytes())

    def test_geen_beeld_is_fail_closed(self) -> None:
        with TemporaryDirectory() as tmp:
            pad = Path(tmp) / "bon.jpg"
            pad.write_bytes(b"dit is geen jpeg maar tekst")

            with self.assertRaises(IngestError):
                voorbewerk(pad, max_lange_zijde=MAX)

    def test_te_veel_pixels_is_fail_closed(self) -> None:
        # Tussen 1x en 2x de pixelgrens is de waarschuwing een fout; ook die wordt IngestError.
        with TemporaryDirectory() as tmp:
            pad = Path(tmp) / "bon.png"
            pad.write_bytes(_png_claiming(12_000, 11_000))
            with self.assertRaises(IngestError):
                voorbewerk(pad, max_lange_zijde=MAX)

    def test_ontbrekend_bestand_is_fail_closed(self) -> None:
        with TemporaryDirectory() as tmp:
            with self.assertRaises(IngestError):
                voorbewerk(Path(tmp) / "bestaat-niet.jpg", max_lange_zijde=MAX)
