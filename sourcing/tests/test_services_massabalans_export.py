"""Tests voor de massabalans-CSV-export (sourcing C8d)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from sourcing.services.massabalans import DriftStatus, MassabalansRegel
from sourcing.services.massabalans_export import (
    KOLOMMEN,
    UTF8_BOM,
    build_massabalans_csv,
    export_rijen,
)


def _regel(**overrides: object) -> MassabalansRegel:
    base: dict[str, object] = {
        "ingredient_id": 1,
        "naam": "Bio Tarwebloem",
        "ingekocht_g": Decimal("50000"),
        "verbruikt_g": Decimal("36000"),
        "verwacht_g": Decimal("14000"),
        "geteld_g": Decimal("13800"),
        "drift_g": Decimal("-200"),
        "meetbaar": True,
        "drift_status": DriftStatus.BINNEN_MARGE,
        "begin_g": Decimal("0"),
        "begin_bron": date(2026, 4, 30),
    }
    base.update(overrides)
    return MassabalansRegel(**base)  # type: ignore[arg-type]


class ExportRijenTests(SimpleTestCase):
    def test_binnen_marge_rij(self) -> None:
        [rij] = export_rijen([_regel()])
        self.assertEqual(
            rij,
            [
                "Bio Tarwebloem",
                "0,0",
                "30-04-2026",
                "50,0",
                "36,0",
                "14,0",
                "13,8",
                "-0,2",
                "Binnen marge",
            ],
        )

    def test_niet_meetbaar_en_geen_telling_woorden(self) -> None:
        [rij] = export_rijen(
            [
                _regel(
                    drift_status=DriftStatus.NIET_MEETBAAR,
                    meetbaar=False,
                    begin_g=None,
                    begin_bron=None,
                    verwacht_g=None,
                    geteld_g=None,
                    drift_g=None,
                )
            ]
        )
        self.assertEqual(rij[1], "niet meetbaar")  # begin
        self.assertEqual(rij[2], "-")  # teldatum
        self.assertEqual(rij[5], "niet meetbaar")  # verwacht
        self.assertEqual(rij[6], "niet geteld")  # geteld
        self.assertEqual(rij[7], "-")  # drift
        self.assertEqual(rij[8], "Niet meetbaar")

    def test_zonder_telling_is_begin_en_verwacht_onbekend(self) -> None:
        [rij] = export_rijen(
            [
                _regel(
                    drift_status=DriftStatus.GEEN_TELLING,
                    begin_g=None,
                    begin_bron=None,
                    verwacht_g=None,
                    geteld_g=None,
                    drift_g=None,
                )
            ]
        )
        self.assertEqual(rij[1:3], ["onbekend", "-"])
        self.assertEqual(rij[5], "onbekend")

    def test_positieve_drift_krijgt_plus(self) -> None:
        [rij] = export_rijen([_regel(drift_g=Decimal("100"))])
        self.assertEqual(rij[7], "+0,1")


class BuildCsvTests(SimpleTestCase):
    def test_csv_heeft_bom_kop_en_datarij(self) -> None:
        content = build_massabalans_csv(
            [_regel()],
            bakkerij="Bakkerij De Korenschoof",
            periode_label="Mei 2026",
            gegenereerd="15-06-2026 10:00",
        )

        self.assertTrue(content.startswith(UTF8_BOM))
        tekst = content.decode("utf-8")
        self.assertIn("Bakkerij: Bakkerij De Korenschoof", tekst)
        self.assertIn("Periode: Mei 2026", tekst)
        self.assertIn(";".join(KOLOMMEN), tekst)
        self.assertIn("Bio Tarwebloem;0,0;30-04-2026;50,0;36,0;14,0;13,8;-0,2;Binnen marge", tekst)
