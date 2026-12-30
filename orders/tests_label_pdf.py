"""Labels 4 per A4 en de pakbon-bytes-afsplitsing (COMMIT_18a)."""

from __future__ import annotations

from io import BytesIO

from django.test import SimpleTestCase
from pypdf import PdfReader

from integrations.vervoerders.nep import NepAdapter
from orders.pdf.labels import labels_op_a4


def _pagina_s(pdf: bytes) -> list[tuple[float, float]]:
    return [
        (round(float(p.mediabox.width)), round(float(p.mediabox.height)))
        for p in PdfReader(BytesIO(pdf)).pages
    ]


class LabelsOpA4Tests(SimpleTestCase):
    def setUp(self) -> None:
        self.label = NepAdapter().haal_label("NEP-1")

    def test_een_label_een_a4(self) -> None:
        self.assertEqual(_pagina_s(labels_op_a4([self.label])), [(595, 842)])

    def test_vijf_labels_twee_vellen(self) -> None:
        self.assertEqual(len(_pagina_s(labels_op_a4([self.label] * 5))), 2)

    def test_vier_labels_een_vel_met_inhoud(self) -> None:
        pdf = labels_op_a4([self.label] * 4)
        tekst = PdfReader(BytesIO(pdf)).pages[0].extract_text()
        self.assertEqual(tekst.count("NEPLABEL"), 4)

    def test_geen_labels_fout(self) -> None:
        with self.assertRaises(ValueError):
            labels_op_a4([])
