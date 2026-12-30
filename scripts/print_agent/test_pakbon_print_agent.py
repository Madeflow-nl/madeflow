"""Unit-tests voor de pakbon-print-agent, zonder Django, printer of netwerk.

Draaien: ``python -m unittest scripts.print_agent.test_pakbon_print_agent`` vanaf de repo-root.
"""

from __future__ import annotations

import http.client
import io
import os
import tempfile
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from scripts.print_agent import pakbon_print_agent as agent

_MODULE = "scripts.print_agent.pakbon_print_agent"


def _config(**overrides: Any) -> agent.Config:
    velden: dict[str, Any] = {
        "url": "https://backoffice.testbakkerij.nl",
        "token": "pba_" + "A" * 43,
        "printer": "canon-pakbon",
        "ha_url": "http://localhost:8123",
        "ha_token": "ha-token",
        "ha_notify": "notify/notify",
        "papier_op_trefwoorden": ("media-empty", "media-needed", "canon-tray-1-empty"),
        "log": Path("/tmp/pakbon-test.log"),  # noqa: S108 - alleen een waarde, nooit geopend
        "bewaak_seconden": 600,
    }
    velden.update(overrides)
    return agent.Config(**velden)


class _Antwoord:
    """Minimaal urlopen-antwoord als contextmanager."""

    def __init__(self, status: int, inhoud: bytes = b"", headers: dict[str, str] | None = None):
        self.status = status
        self._inhoud = inhoud
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._inhoud

    def __enter__(self) -> _Antwoord:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "fout", {}, io.BytesIO(b""))  # type: ignore[arg-type]


class LeesEnvTests(unittest.TestCase):
    def _schrijf(self, inhoud: str, mode: int = 0o600) -> Path:
        handle, pad = tempfile.mkstemp(suffix=".env")
        os.close(handle)
        Path(pad).write_text(inhoud, encoding="utf-8")
        os.chmod(pad, mode)
        self.addCleanup(lambda: Path(pad).unlink(missing_ok=True))
        return Path(pad)

    def test_volledige_env_geeft_config_met_defaults(self) -> None:
        pad = self._schrijf(
            "# commentaar\nMADEFLOW_URL=https://backoffice.testbakkerij.nl/\n"
            "MADEFLOW_TOKEN='pba_x'\nPRINTER=canon-pakbon\nPAPIER_OP_TREFWOORDEN=media-empty, Canon-Leeg\n"
        )
        config = agent.lees_env(pad)
        self.assertEqual(config.url, "https://backoffice.testbakkerij.nl")
        self.assertEqual(config.token, "pba_x")
        self.assertEqual(config.ha_notify, "notify/notify")
        self.assertEqual(config.papier_op_trefwoorden, ("media-empty", "canon-leeg"))
        self.assertEqual(config.bewaak_seconden, 600)
        self.assertEqual(config.ha_token, "")

    def test_ontbrekende_verplichte_sleutel_en_fout_schema_geven_configfout(self) -> None:
        pad = self._schrijf("MADEFLOW_URL=https://x\nPRINTER=canon-pakbon\n")
        with self.assertRaisesRegex(agent.ConfigFout, "MADEFLOW_TOKEN"):
            agent.lees_env(pad)
        pad = self._schrijf("MADEFLOW_URL=ftp://x\nMADEFLOW_TOKEN=t\nPRINTER=p\n")
        with self.assertRaisesRegex(agent.ConfigFout, "https://"):
            agent.lees_env(pad)
        with self.assertRaises(agent.ConfigFout):
            agent.lees_env(Path("/bestaat/niet.env"))

    def test_wereld_leesbaar_env_geeft_waarschuwing_maar_werkt(self) -> None:
        pad = self._schrijf("MADEFLOW_URL=https://x\nMADEFLOW_TOKEN=t\nPRINTER=p\n", mode=0o644)
        with self.assertLogs(agent.logger, level="WARNING") as logs:
            agent.lees_env(pad)
        self.assertIn("rechten op 600", logs.output[0])

    def test_main_vangt_onverwachte_fout_met_push_en_exit_1(self) -> None:
        pad = self._schrijf("MADEFLOW_URL=https://x\nMADEFLOW_TOKEN=t\nPRINTER=p\nLOG=/dev/null\n")
        with (
            patch(f"{_MODULE}.print_ronde", side_effect=http.client.BadStatusLine("kapot")),
            patch(f"{_MODULE}.push_ha") as push,
            patch("sys.stderr", new=io.StringIO()),
        ):
            self.assertEqual(agent.main(["--env", str(pad), "print"]), 1)
        self.assertIn("onverwachte fout (BadStatusLine)", push.call_args.args[2])

    def test_main_met_configfout_geeft_exit_2(self) -> None:
        pad = self._schrijf("PRINTER=p\n")
        with patch("sys.stderr", new=io.StringIO()) as stderr:
            self.assertEqual(agent.main(["--env", str(pad), "print"]), 2)
        self.assertIn("Configfout", stderr.getvalue())


class HaalPdfOpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _config()
        self.pauze = MagicMock()

    def test_200_geeft_bytes_en_aantal_en_stuurt_de_juiste_header(self) -> None:
        antwoord = _Antwoord(200, b"%PDF-1.4 x", {"X-Pakbon-Aantal": "7", "X-Packbon-Paper": "A4"})
        with patch(f"{_MODULE}._open", return_value=antwoord) as open_mock:
            pdf = agent.haal_pdf_op(self.config, date(2026, 9, 19), pauze=self.pauze)
        assert pdf is not None
        self.assertEqual(pdf.aantal, 7)
        self.assertEqual(pdf.papier, "A4")
        self.assertTrue(pdf.inhoud.startswith(b"%PDF"))
        request = open_mock.call_args.args[0]
        self.assertEqual(
            request.full_url, f"{self.config.url}/api/v1/pakbon-print/dag/?datum=2026-09-19"
        )
        self.assertEqual(
            request.get_header("Authorization"), f"PakbonPrintAgent {self.config.token}"
        )
        # Zonder eigen User-Agent blokkeert Cloudflare (error 1010) de standaard Python-urllib.
        self.assertEqual(request.get_header("User-agent"), agent.USER_AGENT)
        self.assertNotIn("urllib", agent.USER_AGENT.lower())
        self.pauze.assert_not_called()

    def test_204_geeft_none(self) -> None:
        with patch(f"{_MODULE}._open", return_value=_Antwoord(204)):
            self.assertIsNone(agent.haal_pdf_op(self.config, pauze=self.pauze))

    def test_401_en_timeout_worden_drie_keer_geprobeerd_met_pauze(self) -> None:
        for fout in (_http_error(401), _http_error(503), TimeoutError("traag")):
            with self.subTest(fout=type(fout).__name__):
                self.pauze.reset_mock()
                with patch(f"{_MODULE}._open", side_effect=fout) as open_mock:
                    with self.assertRaises(agent.OphaalFout):
                        agent.haal_pdf_op(self.config, pauze=self.pauze)
                self.assertEqual(open_mock.call_count, 3)
                self.assertEqual(self.pauze.call_count, 2)

    def test_afgebroken_body_telt_als_geen_verbinding(self) -> None:
        with patch(f"{_MODULE}._open", side_effect=http.client.IncompleteRead(b"%PD")):
            with self.assertRaises(agent.OphaalFout) as caught:
                agent.haal_pdf_op(self.config, pauze=self.pauze)
        self.assertIn("IncompleteRead", str(caught.exception))

    def test_tweede_poging_kan_slagen(self) -> None:
        antwoorden = [_http_error(502), _Antwoord(200, b"%PDF-1.4", {"X-Pakbon-Aantal": "1"})]
        with patch(f"{_MODULE}._open", side_effect=antwoorden):
            pdf = agent.haal_pdf_op(self.config, pauze=self.pauze)
        assert pdf is not None
        self.assertEqual(pdf.aantal, 1)
        self.assertEqual(self.pauze.call_count, 1)


class PrinterStatusTests(unittest.TestCase):
    SCHOON = "printer canon-pakbon is idle.  enabled since ...\n\tAlerts: none\n"
    LEEG = "printer canon-pakbon is idle.\n\tAlerts: media-empty-warning, media-needed\n"
    CANON = "printer canon-pakbon is idle.\n\tAlerts: canon-tray-1-empty\n"
    JAM = "printer canon-pakbon is idle.\n\tAlerts: media-jam-error\n"

    def test_parser_herkent_schoon_papier_op_canon_variant_en_storing(self) -> None:
        config = _config()
        self.assertEqual(agent.lees_printerstatus(config, uitvoer=self.SCHOON).toestand, "schoon")
        self.assertEqual(agent.lees_printerstatus(config, uitvoer=self.LEEG).toestand, "papier_op")
        self.assertEqual(agent.lees_printerstatus(config, uitvoer=self.CANON).toestand, "papier_op")
        self.assertEqual(agent.lees_printerstatus(config, uitvoer=self.JAM).toestand, "storing")

    def test_lpstat_die_ontbreekt_telt_als_storing(self) -> None:
        with patch(f"{_MODULE}._run", side_effect=FileNotFoundError("geen lpstat")):
            status = agent.lees_printerstatus(_config())
        self.assertEqual(status.toestand, "storing")


class BewaakJobTests(unittest.TestCase):
    def _bewaak(self, statussen: list[str], klaar: list[bool]) -> tuple[str, MagicMock]:
        config = _config(bewaak_seconden=90)
        tijd = iter(range(0, 10_000, 30))
        with (
            patch(
                f"{_MODULE}.lees_printerstatus",
                side_effect=[agent.PrinterStatus(s, "") for s in statussen],  # type: ignore[arg-type]
            ),
            patch(
                f"{_MODULE}.job_toestand", side_effect=["klaar" if k else "wacht" for k in klaar]
            ),
            patch(f"{_MODULE}.push_ha") as push,
        ):
            uitkomst = agent.bewaak_job(
                config, "canon-pakbon-12", 5, klok=lambda: float(next(tijd)), pauze=MagicMock()
            )
        return uitkomst, push

    def test_wachtrij_dan_klaar_geeft_klaar_zonder_push(self) -> None:
        uitkomst, push = self._bewaak(["schoon", "schoon"], [False, True])
        self.assertEqual(uitkomst, "klaar")
        push.assert_not_called()

    def test_job_weg_is_klaar_ook_als_de_printer_daarna_papier_op_meldt(self) -> None:
        uitkomst, push = self._bewaak(["papier_op", "papier_op"], [False, True])
        self.assertEqual(uitkomst, "klaar")
        self.assertEqual(push.call_count, 1)  # alleen zolang de job nog wachtte

        uitkomst, push = self._bewaak(["papier_op"], [True])
        self.assertEqual(uitkomst, "klaar")
        push.assert_not_called()

    def test_papier_op_tijdens_printen_geeft_precies_een_push(self) -> None:
        uitkomst, push = self._bewaak(
            ["schoon", "papier_op", "papier_op", "papier_op"], [False] * 4
        )
        self.assertEqual(uitkomst, "papier_op")
        self.assertEqual(push.call_count, 1)
        self.assertEqual(push.call_args.args[2], "A5-lade is leeg, 5 pakbonnen wachten")

    def test_na_timeout_nog_in_wachtrij_geeft_een_wachtrij_push(self) -> None:
        uitkomst, push = self._bewaak(["schoon"] * 5, [False] * 5)
        self.assertEqual(uitkomst, "wachtrij")
        self.assertEqual(push.call_count, 1)
        self.assertIn("in de wachtrij", push.call_args.args[2])


class StuurNaarPrinterTests(unittest.TestCase):
    def _lp(self, argv: list[str]) -> Any:
        self.argv = argv
        return MagicMock(returncode=0, stdout="request id is canon-pakbon-12 (1 file(s))")

    def test_papierformaat_van_de_server_bepaalt_de_media_optie(self) -> None:
        for papier, media in (("A5", "media=iso_a5_148x210mm"), ("A4", "media=iso_a4_210x297mm")):
            with self.subTest(papier=papier), patch(f"{_MODULE}._run", side_effect=self._lp):
                job = agent.stuur_naar_printer(_config(), Path("/tmp/x.pdf"), papier)  # noqa: S108
            self.assertEqual(job, "canon-pakbon-12")
            self.assertIn(media, self.argv)

    def test_onbekend_formaat_valt_terug_op_a5(self) -> None:
        with (
            patch(f"{_MODULE}._run", side_effect=self._lp),
            self.assertLogs(agent.logger, "WARNING"),
        ):
            agent.stuur_naar_printer(_config(), Path("/tmp/x.pdf"), "B5")  # noqa: S108
        self.assertIn("media=iso_a5_148x210mm", self.argv)


class JobToestandTests(unittest.TestCase):
    def _run(self, wachtrij: str, state: str | None, wachtrij_rc: int = 0, ipp_rc: int = 0) -> Any:
        def fake(argv: list[str]) -> Any:
            if argv[0] == "lpstat":
                return MagicMock(returncode=wachtrij_rc, stdout=wachtrij)
            self.ipptool_argv = argv
            uitvoer = f"        job-state (enum) = {state}\n" if state else "geen state\n"
            return MagicMock(returncode=ipp_rc, stdout=uitvoer)

        return fake

    def test_wacht_klaar_en_afgebroken(self) -> None:
        config = _config()
        with patch(f"{_MODULE}._run", side_effect=self._run("canon-pakbon-12 root 1024", None)):
            self.assertEqual(agent.job_toestand(config, "canon-pakbon-12"), "wacht")
        with patch(f"{_MODULE}._run", side_effect=self._run("", "completed")):
            self.assertEqual(agent.job_toestand(config, "canon-pakbon-12"), "klaar")
        self.assertEqual(self.ipptool_argv[:2], ["ipptool", "-tv"])
        self.assertEqual(self.ipptool_argv[2], "ipp://localhost/jobs/12")
        for state in ("aborted", "canceled"):
            with patch(f"{_MODULE}._run", side_effect=self._run("", state)):
                self.assertEqual(agent.job_toestand(config, "canon-pakbon-12"), "afgebroken")
        with patch(f"{_MODULE}._run", side_effect=self._run("", "processing")):
            self.assertEqual(agent.job_toestand(config, "canon-pakbon-12"), "wacht")

    def test_zonder_bruikbare_ipptool_valt_terug_op_klaar_met_waarschuwing(self) -> None:
        for fake in (
            self._run("", "completed", ipp_rc=1),
            self._run("", None),
        ):
            with (
                patch(f"{_MODULE}._run", side_effect=fake),
                self.assertLogs(agent.logger, level="WARNING"),
            ):
                self.assertEqual(agent.job_toestand(_config(), "canon-pakbon-12"), "klaar")

    def test_falende_lpstat_o_telt_als_wachten_niet_als_klaar(self) -> None:
        with (
            patch(f"{_MODULE}._run", side_effect=self._run("", "completed", wachtrij_rc=1)),
            self.assertLogs(agent.logger, level="WARNING"),
        ):
            self.assertEqual(agent.job_toestand(_config(), "canon-pakbon-12"), "wacht")

    def test_afgebroken_job_geeft_push_en_uitkomst_afgebroken(self) -> None:
        with (
            patch(f"{_MODULE}.job_toestand", return_value="afgebroken"),
            patch(f"{_MODULE}.push_ha") as push,
        ):
            uitkomst = agent.bewaak_job(
                _config(), "canon-pakbon-12", 4, klok=lambda: 0.0, pauze=MagicMock()
            )
        self.assertEqual(uitkomst, "afgebroken")
        self.assertIn("afgebroken", push.call_args.args[2])


class PushHaTests(unittest.TestCase):
    def test_bouwt_url_header_en_body(self) -> None:
        with patch(f"{_MODULE}._open", return_value=_Antwoord(200)) as open_mock:
            self.assertTrue(agent.push_ha(_config(), "Pakbonnen", "A5-lade is leeg"))
        request = open_mock.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "http://localhost:8123/api/services/notify/notify",
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer ha-token")
        self.assertEqual(request.data, b'{"title": "Pakbonnen", "message": "A5-lade is leeg"}')
        self.assertEqual(open_mock.call_args.args[1], agent.PUSH_TIMEOUT)

    def test_zonder_token_of_bij_fout_false_zonder_exception(self) -> None:
        with patch(f"{_MODULE}._open") as open_mock:
            with self.assertLogs(agent.logger, level="WARNING"):
                self.assertFalse(agent.push_ha(_config(ha_token=""), "t", "b"))
        open_mock.assert_not_called()
        with patch(f"{_MODULE}._open", side_effect=urllib.error.URLError("weg")):
            with self.assertLogs(agent.logger, level="WARNING"):
                self.assertFalse(agent.push_ha(_config(), "t", "b"))


class PrintRondeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _config()
        self.pdf = agent.OpgehaaldePdf(inhoud=b"%PDF-1.4 test", aantal=3)
        self.gezien: list[Path] = []

    def _stuur(self, config: agent.Config, pad: Path, papier: str = "A5") -> str:
        self.gezien.append(pad)
        self.assertTrue(pad.exists())
        self.assertEqual(pad.read_bytes(), self.pdf.inhoud)
        return "canon-pakbon-12"

    def test_happy_path_print_en_ruimt_tijdelijk_bestand_op(self) -> None:
        with (
            patch(f"{_MODULE}.lees_printerstatus", return_value=agent.PrinterStatus("schoon", "")),
            patch(f"{_MODULE}.haal_pdf_op", return_value=self.pdf),
            patch(f"{_MODULE}.stuur_naar_printer", side_effect=self._stuur),
            patch(f"{_MODULE}.bewaak_job", return_value="klaar"),
            patch(f"{_MODULE}.push_ha") as push,
            self.assertLogs(agent.logger, level="INFO") as logs,
        ):
            self.assertEqual(agent.print_ronde(self.config, date(2026, 9, 19)), 0)
        push.assert_not_called()
        self.assertFalse(self.gezien[0].exists())
        self.assertIn(
            "datum=2026-09-19 aantal=3 job=canon-pakbon-12 status=schoon uitkomst=klaar",
            logs.output[-1],
        )

    def test_printfout_ruimt_op_pusht_en_geeft_1(self) -> None:
        def stuur_en_faal(config: agent.Config, pad: Path, papier: str = "A5") -> str:
            self.gezien.append(pad)
            raise RuntimeError("lp mislukt")

        with (
            patch(f"{_MODULE}.lees_printerstatus", return_value=agent.PrinterStatus("schoon", "")),
            patch(f"{_MODULE}.haal_pdf_op", return_value=self.pdf),
            patch(f"{_MODULE}.stuur_naar_printer", side_effect=stuur_en_faal),
            patch(f"{_MODULE}.push_ha") as push,
            self.assertLogs(agent.logger, level="ERROR"),
        ):
            self.assertEqual(agent.print_ronde(self.config), 1)
        self.assertFalse(self.gezien[0].exists())
        self.assertIn("niet geprint", push.call_args.args[2])

    def test_ophaalfout_pusht_reden_en_geeft_1(self) -> None:
        with (
            patch(f"{_MODULE}.lees_printerstatus", return_value=agent.PrinterStatus("schoon", "")),
            patch(f"{_MODULE}.haal_pdf_op", side_effect=agent.OphaalFout("HTTP 401")),
            patch(f"{_MODULE}.push_ha") as push,
            self.assertLogs(agent.logger, level="ERROR"),
        ):
            self.assertEqual(agent.print_ronde(self.config, date(2026, 9, 19)), 1)
        self.assertEqual(
            push.call_args.args[2], "Pakbonnen van 2026-09-19 niet opgehaald: HTTP 401"
        )

    def test_lege_dag_geeft_0_zonder_print_en_lade_leeg_vooraf_pusht_een_keer(self) -> None:
        with (
            patch(
                f"{_MODULE}.lees_printerstatus", return_value=agent.PrinterStatus("papier_op", "")
            ),
            patch(f"{_MODULE}.haal_pdf_op", return_value=None),
            patch(f"{_MODULE}.stuur_naar_printer") as stuur,
            patch(f"{_MODULE}.push_ha") as push,
            self.assertLogs(agent.logger, level="INFO"),
        ):
            self.assertEqual(agent.print_ronde(self.config), 0)
        stuur.assert_not_called()
        push.assert_not_called()

        with (
            patch(
                f"{_MODULE}.lees_printerstatus", return_value=agent.PrinterStatus("papier_op", "")
            ),
            patch(f"{_MODULE}.haal_pdf_op", return_value=self.pdf),
            patch(f"{_MODULE}.stuur_naar_printer", return_value="canon-pakbon-13"),
            patch(f"{_MODULE}.bewaak_job", return_value="papier_op") as bewaak,
            patch(f"{_MODULE}.push_ha") as push,
            self.assertLogs(agent.logger, level="INFO"),
        ):
            self.assertEqual(agent.print_ronde(self.config), 1)
        self.assertEqual(push.call_count, 1)
        self.assertEqual(push.call_args.args[2], "A5-lade is leeg, 3 pakbonnen wachten")
        self.assertTrue(bewaak.call_args.kwargs["al_gepusht"])


if __name__ == "__main__":
    unittest.main()


class ProductielijstRondeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _config()
        self.pdf = agent.OpgehaaldePdf(inhoud=b"%PDF-1.4 lijst", aantal=0)

    def test_haalt_twee_dagen_op_en_print_op_a4_zonder_push(self) -> None:
        gezien: list[Path] = []

        def stuur(config: agent.Config, pad: Path, papier: str = "A5", **kwargs: Any) -> str:
            gezien.append(pad)
            self.assertEqual(pad.read_bytes(), self.pdf.inhoud)
            self.assertEqual(kwargs["opties"], ("media=iso_a4_210x297mm",))
            return "canon-pakbon-40"

        with (
            patch(f"{_MODULE}.haal_pdf_op", return_value=self.pdf) as haal,
            patch(f"{_MODULE}.stuur_naar_printer", side_effect=stuur),
            patch(f"{_MODULE}.push_ha") as push,
            self.assertLogs(agent.logger, level="INFO") as logs,
        ):
            self.assertEqual(agent.productielijst_ronde(self.config, date(2026, 11, 19)), 0)

        self.assertEqual(
            haal.call_args.kwargs["url"],
            "https://backoffice.testbakkerij.nl/api/v1/productielijst-print/"
            "?start=2026-11-19&dagen=2",
        )
        push.assert_not_called()
        self.assertFalse(gezien[0].exists())
        self.assertIn(
            "productielijst=2026-11-19+2d job=canon-pakbon-40 uitkomst=verstuurd", logs.output[-1]
        )

    def test_niets_te_bakken_print_niet_en_geeft_0(self) -> None:
        with (
            patch(f"{_MODULE}.haal_pdf_op", return_value=None),
            patch(f"{_MODULE}.stuur_naar_printer") as stuur,
            self.assertLogs(agent.logger, level="INFO") as logs,
        ):
            self.assertEqual(agent.productielijst_ronde(self.config, date(2026, 11, 19)), 0)

        stuur.assert_not_called()
        self.assertIn("uitkomst=niets_te_bakken", logs.output[-1])

    def test_ophaalfout_en_printfout_geven_1_met_een_logregel(self) -> None:
        with (
            patch(f"{_MODULE}.haal_pdf_op", side_effect=agent.OphaalFout("HTTP 503")),
            self.assertLogs(agent.logger, level="ERROR") as logs,
        ):
            self.assertEqual(agent.productielijst_ronde(self.config), 1)
        self.assertIn("uitkomst=niet_opgehaald reden=HTTP 503", logs.output[-1])

        with (
            patch(f"{_MODULE}.haal_pdf_op", return_value=self.pdf),
            patch(f"{_MODULE}.stuur_naar_printer", side_effect=RuntimeError("lp mislukt")),
            self.assertLogs(agent.logger, level="ERROR") as logs,
        ):
            self.assertEqual(agent.productielijst_ronde(self.config), 1)
        self.assertIn("uitkomst=printfout reden=lp mislukt", logs.output[-1])

    def test_haal_pdf_op_gebruikt_de_meegegeven_url_met_het_agent_token(self) -> None:
        url = "https://backoffice.testbakkerij.nl/api/v1/productielijst-print/?start=2026-11-19&dagen=2"
        with patch(f"{_MODULE}._open", return_value=_Antwoord(200, b"%PDF-1.4 x")) as open_:
            pdf = agent.haal_pdf_op(self.config, url=url)

        assert pdf is not None
        request = open_.call_args.args[0]
        self.assertEqual(request.full_url, url)
        self.assertEqual(
            request.get_header("Authorization"), f"PakbonPrintAgent {self.config.token}"
        )

    def test_lp_krijgt_elke_optie_als_eigen_o_argument(self) -> None:
        config = _config(productielijst_opties=("media=iso_a4_210x297mm", "InputSlot=Tray2"))
        klaar = MagicMock(returncode=0, stdout="request id is canon-pakbon-41 (1 file(s))\n")
        pdf_pad = Path("lijst.pdf")
        with patch(f"{_MODULE}._run", return_value=klaar) as run:
            job = agent.stuur_naar_printer(config, pdf_pad, opties=config.productielijst_opties)

        self.assertEqual(job, "canon-pakbon-41")
        verwacht = ["lp", "-d", "canon-pakbon", "-o", "media=iso_a4_210x297mm"]
        verwacht += ["-o", "InputSlot=Tray2", "lijst.pdf"]
        self.assertEqual(run.call_args.args[0], verwacht)

    def test_main_kiest_de_productielijst_actie(self) -> None:
        with tempfile.TemporaryDirectory() as map_:
            env = Path(map_) / "agent.env"
            env.write_text(
                "MADEFLOW_URL=https://backoffice.testbakkerij.nl\nMADEFLOW_TOKEN=x\n"
                f"PRINTER=canon-pakbon\nLOG={map_}/agent.log\n"
                "PRODUCTIELIJST_LP_OPTIES=media=iso_a4_210x297mm,InputSlot=Tray2\n",
                encoding="utf-8",
            )
            os.chmod(env, 0o600)
            with patch(f"{_MODULE}.productielijst_ronde", return_value=0) as ronde:
                code = agent.main(
                    ["--env", str(env), "productielijst", "--start", "2026-11-21", "--dagen", "2"]
                )

        self.assertEqual(code, 0)
        config, start, dagen = ronde.call_args.args
        self.assertEqual((start, dagen), (date(2026, 11, 21), 2))
        self.assertEqual(
            config.productielijst_opties, ("media=iso_a4_210x297mm", "InputSlot=Tray2")
        )
