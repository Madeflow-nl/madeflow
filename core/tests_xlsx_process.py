"""Echte kleine parserprocessen: protocol, omgeving, cursor en tijdgrens."""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.test import SimpleTestCase

from core.xlsx_limits import XlsxError
from core.xlsx_process import extract_xlsx


class XlsxProcessTests(SimpleTestCase):
    def test_leesfout_herstelt_cursor_en_start_geen_proces(self) -> None:
        source = io.BytesIO(b"fictieve invoer")
        source.seek(3)
        with (
            patch.object(source, "read", side_effect=OSError("fictieve leesfout")),
            patch("core.xlsx_process.subprocess.run") as run,
            self.assertRaises(XlsxError),
        ):
            extract_xlsx(source)
        self.assertEqual(source.tell(), 3)
        run.assert_not_called()

    def _script(self, code: str) -> Path:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "test_worker.py"
        path.write_text(code)
        return path

    def test_geen_applicatiesecrets_en_cursor_blijft_behouden(self) -> None:
        script = self._script(
            'import json,os; print(json.dumps({"ok":True,"text":json.dumps(dict(os.environ))}))'
        )
        source = io.BytesIO(b"fictieve invoer")
        source.seek(3)
        with (
            patch("core.xlsx_process._WORKER", script),
            patch.dict(
                "os.environ", {"DATABASE_URL": "not-for-child", "SECRET_KEY": "not-for-child"}
            ),
        ):
            environment = json.loads(extract_xlsx(source))
        self.assertNotIn("SECRET_KEY", environment)
        self.assertNotIn("DATABASE_URL", environment)
        self.assertEqual(environment["OPENPYXL_LXML"], "False")
        self.assertEqual(source.tell(), 3)

    def test_timeout_doodt_het_echte_parserproces(self) -> None:
        script = self._script("import time; time.sleep(10)")
        processes: list[subprocess.Popen[bytes]] = []
        original = subprocess.Popen

        def start(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
            process = original(*args, **kwargs)
            processes.append(process)
            return process

        with (
            patch("core.xlsx_process._WORKER", script),
            patch("core.xlsx_process.PARSER_TIMEOUT_SECONDS", 0.1),
            patch("core.xlsx_process.subprocess.Popen", side_effect=start),
            self.assertRaises(XlsxError),
        ):
            extract_xlsx(io.BytesIO(b"fictief"))
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())

    def test_werkelijke_bytes_begrensd_voor_processtart(self) -> None:
        with (
            patch("core.xlsx_process.MAX_INPUT_BYTES", 4),
            patch("core.xlsx_process.subprocess.run") as run,
            self.assertRaises(XlsxError),
        ):
            extract_xlsx(io.BytesIO(b"12345"))
        run.assert_not_called()

    def test_onvolledig_of_te_groot_procesantwoord_faalt_gesloten(self) -> None:
        for code in (
            'print("geen JSON")',
            'print("[]")',
            'raise RuntimeError("fictief")',
            'print("x"*100)',
        ):
            with (
                self.subTest(code=code),
                patch("core.xlsx_process._WORKER", self._script(code)),
                patch("core.xlsx_process._MAX_RESPONSE_BYTES", 50),
                self.assertRaises(XlsxError),
            ):
                extract_xlsx(io.BytesIO(b"fictief"))
