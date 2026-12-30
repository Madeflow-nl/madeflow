"""Geen nieuwe tests met een datumvenster uit de echte klok (ADR-0009).

Zie ``tests/determinism_checks.py`` voor de reden en de regel.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from tests.architecture_checks import PROJECT_ROOT
from tests.determinism_checks import (
    find_relative_date_window_in_tests,
    load_datumvenster_allowlist,
)

# Aantal bestaande overtreders op 22 november 2026. Dit getal mag alleen omlaag: maak een
# test deterministisch, haal hem van de lijst en verlaag het getal mee.
MAX_BESTAANDE_OVERTREDERS = 315


class DatumvensterUitDeEchteKlokTests(SimpleTestCase):
    def test_geen_nieuwe_test_met_een_datumvenster_uit_de_echte_klok(self) -> None:
        violations = find_relative_date_window_in_tests(PROJECT_ROOT, load_datumvenster_allowlist())
        self.assertEqual(
            violations,
            [],
            "Nieuwe test die een datum afleidt als 'vandaag plus of min een aantal dagen' op de "
            "echte klok. Zo'n test hangt af van de dag waarop hij draait (morgen valt op zondag in "
            "de volgende week). Erf van FrozenTimeMixin of mock de tijd; zet hem NIET op "
            "tests/determinism_allowlist.json, die lijst krimpt alleen:\n\n"
            + "\n".join(violations),
        )

    def test_lijst_met_bestaande_overtreders_groeit_niet(self) -> None:
        self.assertLessEqual(len(load_datumvenster_allowlist()), MAX_BESTAANDE_OVERTREDERS)

    def test_wie_van_de_lijst_af_kan_staat_er_niet_meer_op(self) -> None:
        """Een klasse die niet meer overtreedt moet van de lijst, anders krimpt hij nooit."""
        allowlist = load_datumvenster_allowlist()
        nog_overtreders = {
            v.split(" (regel")[0] for v in find_relative_date_window_in_tests(PROJECT_ROOT, set())
        }
        self.assertEqual(
            sorted(allowlist - nog_overtreders),
            [],
            "Deze klassen overtreden niet meer; haal ze uit datumvenster_allowlist in "
            "tests/determinism_allowlist.json en verlaag MAX_BESTAANDE_OVERTREDERS.",
        )


class DatumvensterScannerSelfTests(SimpleTestCase):
    def _scan(self, source: str, allowlist: set[str] | None = None) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app" / "tests_x.py").write_text(source, encoding="utf-8")
            return find_relative_date_window_in_tests(root, allowlist or set())

    def test_self_detecteert_morgen_op_de_echte_klok(self) -> None:
        source = (
            "class XTests(TestCase):\n"
            "    def test_x(self):\n"
            "        morgen = timezone.localdate() + timedelta(days=1)\n"
        )
        [violation] = self._scan(source)
        self.assertIn("app/tests_x.py:XTests (regel 3)", violation)

    def test_self_detecteert_via_een_tussenvariabele_en_een_attribuut(self) -> None:
        for toewijzing, gebruik in (
            ("vandaag = date.today()", "vandaag - timedelta(days=7)"),
            ("self.vandaag = timezone.now().date()", "self.vandaag + timedelta(weeks=1)"),
        ):
            with self.subTest(toewijzing=toewijzing):
                source = (
                    "class XTests(TestCase):\n"
                    "    def setUp(self):\n"
                    f"        {toewijzing}\n"
                    "    def test_x(self):\n"
                    f"        dag = {gebruik}\n"
                )
                self.assertEqual(len(self._scan(source)), 1)

    def test_self_slaat_een_vaste_klok_over(self) -> None:
        source = (
            "class XTests(FrozenTimeMixin, TestCase):\n"
            "    def test_x(self):\n"
            "        morgen = timezone.localdate() + timedelta(days=1)\n"
        )
        self.assertEqual(self._scan(source), [])

    def test_self_slaat_een_methode_met_tijd_mock_over(self) -> None:
        source = (
            "class XTests(TestCase):\n"
            "    @patch('django.utils.timezone.localdate')\n"
            "    def test_x(self, m):\n"
            "        morgen = timezone.localdate() + timedelta(days=1)\n"
        )
        self.assertEqual(self._scan(source), [])

    def test_self_laat_een_vaste_datum_en_een_tijdstip_met_rust(self) -> None:
        source = (
            "class XTests(TestCase):\n"
            "    def test_x(self):\n"
            "        dag = date(2026, 5, 6) + timedelta(days=1)\n"
            "        oud = timezone.now() - timedelta(hours=2)\n"
            "        vandaag = timezone.localdate()\n"
        )
        self.assertEqual(self._scan(source), [])

    def test_self_respecteert_de_lijst(self) -> None:
        source = (
            "class XTests(TestCase):\n"
            "    def test_x(self):\n"
            "        morgen = date.today() + timedelta(days=1)\n"
        )
        self.assertEqual(self._scan(source, {"app/tests_x.py:XTests"}), [])
