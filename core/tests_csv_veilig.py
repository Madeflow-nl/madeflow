"""CSV-exports voeren geen formule uit die een klant in zijn naam of adres zet."""

from __future__ import annotations

import io

from django.test import SimpleTestCase

from core.csv_veilig import veilige_cel, veilige_writer


class VeiligeCelTests(SimpleTestCase):
    def test_formule_krijgt_een_apostrof(self) -> None:
        for waarde in (
            '=HYPERLINK("http://x","klik")',
            "=1+1",
            "@SUM(A1)",
            "+SUM(A1)",
            "-cmd|' /C calc'!A0",
            "\tx",
        ):
            with self.subTest(waarde=waarde):
                self.assertEqual(veilige_cel(waarde), "'" + waarde)

    def test_gewone_tekst_en_getallen_blijven_gelijk(self) -> None:
        for waarde in (
            "Bakkerij X",
            "-12,50",
            "-12.50",
            "+5",
            "1.234,56",
            "-",
            "-5.0%",
            "+31 6 12345678",
            "+31 (0)6-12345678",
            "",
            None,
            7,
            -3.5,
        ):
            with self.subTest(waarde=waarde):
                self.assertEqual(veilige_cel(waarde), waarde)

    def test_writer_schrijft_de_veilige_cel(self) -> None:
        uit = io.StringIO()
        writer = veilige_writer(uit, delimiter=";", lineterminator="\n")
        writer.writerow(["=1+1", "-12,50", "Jansen"])
        writer.writerows([["@x", 3]])
        self.assertEqual(uit.getvalue(), "'=1+1;-12,50;Jansen\n'@x;3\n")
