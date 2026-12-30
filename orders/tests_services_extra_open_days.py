"""Parser voor de extra open dagen uit het locatieformulier."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from orders.services.extra_open_days import LocationDays, parse_extra_open_days

VANDAAG = date(2026, 11, 15)
DO_ZO = LocationDays(open_days=[4, 5, 6, 7])


class ParseExtraOpenDaysTests(SimpleTestCase):
    """Bewust zonder database: de parser is een pure functie."""

    def _parse(
        self,
        rows: list[tuple[str, str, str]],
        location: LocationDays = DO_ZO,
    ) -> dict[str, dict[str, str]]:
        return parse_extra_open_days(
            [r[0] for r in rows],
            [r[1] for r in rows],
            [r[2] for r in rows],
            today=VANDAAG,
            location=location,
        )

    def _fout(self, rows: list[tuple[str, str, str]], location: LocationDays = DO_ZO) -> str:
        with self.assertRaises(ValidationError) as ctx:
            self._parse(rows, location)
        return " ".join(ctx.exception.messages)

    def test_geldige_rij_wordt_het_json_veld(self) -> None:
        self.assertEqual(
            self._parse([("2026-12-23", "08:00", "13:00")]),
            {"2026-12-23": {"from": "08:00", "until": "13:00"}},
        )

    def test_lege_rijen_tellen_niet_mee_en_uitkomst_is_gesorteerd(self) -> None:
        uit = self._parse(
            [("2026-12-30", "09:00", "12:00"), ("", "", ""), ("2026-12-23", "08:00:00", "13:00")]
        )
        self.assertEqual(list(uit), ["2026-12-23", "2026-12-30"])
        self.assertEqual(uit["2026-12-23"]["from"], "08:00")  # seconden van de browser vallen weg

    def test_vandaag_mag_gisteren_niet(self) -> None:
        self.assertIn("2026-11-18", self._parse([("2026-11-18", "08:00", "13:00")]))
        self.assertIn("ligt in het verleden", self._fout([("2026-11-11", "08:00", "13:00")]))

    def test_gewone_open_dag_wordt_geweigerd_met_dagnaam(self) -> None:
        fout = self._fout([("2026-12-25", "08:00", "11:00")])
        self.assertEqual(fout, "Op vrijdag is deze locatie al open.")

    def test_locatie_die_elke_dag_open_is_heeft_geen_extra_dag_nodig(self) -> None:
        fout = self._fout([("2026-12-23", "08:00", "13:00")], LocationDays(open_days=[]))
        self.assertIn("elke dag open", fout)

    def test_dubbele_datum_wordt_geweigerd(self) -> None:
        fout = self._fout([("2026-12-23", "08:00", "13:00"), ("2026-12-23", "14:00", "16:00")])
        self.assertIn("23-12-2026 staat er twee keer", fout)

    def test_begintijd_moet_voor_eindtijd_liggen(self) -> None:
        self.assertIn("begintijd vóór de eindtijd", self._fout([("2026-12-23", "13:00", "08:00")]))
        self.assertIn("begintijd vóór de eindtijd", self._fout([("2026-12-23", "08:00", "08:00")]))

    def test_halve_rij_en_rommel_worden_geweigerd(self) -> None:
        self.assertIn("datum, een begintijd en een eindtijd", self._fout([("2026-12-23", "", "")]))
        self.assertIn("datum, een begintijd en een eindtijd", self._fout([("", "08:00", "13:00")]))
        self.assertIn("Ongeldige datum", self._fout([("23-12-2026", "08:00", "13:00")]))
        self.assertIn("Ongeldige tijd", self._fout([("2026-12-23", "acht", "13:00")]))
        with self.assertRaises(ValidationError):
            parse_extra_open_days(["2026-12-23"], [], [], today=VANDAAG, location=DO_ZO)

    def test_buiten_de_periode_wordt_geweigerd(self) -> None:
        tijdelijk = LocationDays(open_days=[6], available_until=date(2026, 12, 20))
        self.assertIn(
            "buiten de periode", self._fout([("2026-12-23", "08:00", "13:00")], tijdelijk)
        )

    def test_meer_dan_dertig_wordt_geweigerd(self) -> None:
        woensdagen = [date.fromordinal(date(2026, 12, 2).toordinal() + 7 * i) for i in range(31)]
        fout = self._fout([(d.isoformat(), "08:00", "13:00") for d in woensdagen])
        self.assertIn("Maximaal 30", fout)

    def test_verleden_dagen_van_de_locatie_blijven_bewaard(self) -> None:
        bestaand = LocationDays(
            open_days=[4, 5, 6, 7],
            existing={
                "2026-11-04": {"from": "08:00", "until": "13:00"},  # verleden: blijft
                "2026-12-23": {"from": "08:00", "until": "13:00"},  # toekomst: niet ingestuurd
            },
        )
        self.assertEqual(
            self._parse([("2026-12-30", "09:00", "12:00")], bestaand),
            {
                "2026-11-04": {"from": "08:00", "until": "13:00"},
                "2026-12-30": {"from": "09:00", "until": "12:00"},
            },
        )

    def test_verleden_dagen_tellen_niet_mee_voor_het_maximum(self) -> None:
        # Koude blik 15 nov 2026: wie ooit 30 extra dagen had, kon geen nieuwe meer toevoegen.
        verleden = {
            date.fromordinal(VANDAAG.toordinal() - 1 - i).isoformat(): {
                "from": "08:00",
                "until": "13:00",
            }
            for i in range(30)
        }
        bestaand = LocationDays(open_days=[4, 5, 6, 7], existing=verleden)
        uit = self._parse([("2026-12-23", "08:00", "13:00")], bestaand)
        self.assertIn("2026-12-23", uit)
        self.assertEqual(len(uit), 31)

    def test_verleden_dagen_ouder_dan_zestig_dagen_vervallen(self) -> None:
        bestaand = LocationDays(
            open_days=[4, 5, 6, 7],
            existing={
                "2026-08-05": {"from": "08:00", "until": "13:00"},  # ruim 60 dagen terug
                "2026-11-04": {"from": "08:00", "until": "13:00"},
            },
        )
        self.assertEqual(list(self._parse([], bestaand)), ["2026-11-04"])
