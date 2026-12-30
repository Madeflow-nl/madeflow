"""Vaste procesgrens rond onbetrouwbare XLSX, zonder applicatie-env in de parser."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO

from core.xlsx_limits import MAX_INPUT_BYTES, MAX_TEXT_BYTES, XlsxError

PARSER_TIMEOUT_SECONDS = 15
_WORKER = Path(__file__).with_name("xlsx_worker.py")
_MAX_RESPONSE_BYTES = MAX_TEXT_BYTES * 2 + 1024


def extract_xlsx(source: BinaryIO) -> str:
    """Lees begrensde bytes, herstel de cursor en lever alleen begrensde parsertekst."""
    # audit: geen gebruikersactie - tijdelijke inhoudsvalidatie, zonder persistente opslag.
    try:
        position = source.tell()
        try:
            source.seek(0)
            raw = source.read(MAX_INPUT_BYTES + 1)
        finally:
            source.seek(position)
    except (OSError, ValueError) as exc:
        raise XlsxError("Excelbestand kon niet worden gelezen.") from exc
    if not raw or len(raw) > MAX_INPUT_BYTES:
        raise XlsxError("Excelbestand is leeg of groter dan 25 MB.")
    try:
        with tempfile.TemporaryFile() as output:
            # Vaste executable/argv, geen shell. Timeout doodt en wacht op dit ene proces.
            result = subprocess.run(  # noqa: S603
                [sys.executable, "-I", str(_WORKER)],
                input=raw,
                stdout=output,
                stderr=subprocess.DEVNULL,
                timeout=PARSER_TIMEOUT_SECONDS,
                check=False,
                env={"PATH": os.defpath, "OPENPYXL_LXML": "False"},
            )
            output.seek(0)
            response = output.read(_MAX_RESPONSE_BYTES + 1)
        if result.returncode or len(response) > _MAX_RESPONSE_BYTES:
            raise XlsxError("Excelbestand kon niet veilig worden gelezen.")
        data = json.loads(response)
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise XlsxError("Excelbestand is ongeldig of te omvangrijk.")
        text = data.get("text")
        if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise XlsxError("Excelbestand bevat te veel tekst.")
        return text
    except subprocess.TimeoutExpired as exc:
        raise XlsxError(
            "Excelbestand kost te veel rekentijd. Gebruik een kleiner bestand."
        ) from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise XlsxError("Excelbestand kon niet veilig worden gelezen.") from exc
