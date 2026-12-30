"""Zelfstandig XLSX-parserproces. Alleen stdin/stdout, geen Django of credentials."""

from __future__ import annotations

import io
import json
import resource
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from openpyxl.worksheet.worksheet import Worksheet


def _limits() -> None:
    # Linux is de ondersteunde container-runtime; elders niet stil onbeperkt parsen.
    if sys.platform != "linux":
        raise RuntimeError("Begrensde Excel-parser vereist de Linux-container.")
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _sheet_lines(name: str, values: Worksheet, formulas: Worksheet) -> Iterator[str]:
    from core.xlsx_limits import MAX_TEXT_BYTES

    yield ""
    yield f"## TAB: {name} ({values.max_row}x{values.max_column})"
    merged = [str(r) for r in values.merged_cells.ranges]
    if merged:
        yield f"Samengevoegde cellen: {', '.join(merged)}"
    for row in range(1, values.max_row + 1):
        cells = []
        size = 0
        for col in range(1, values.max_column + 1):
            cell = values.cell(row=row, column=col)
            formula = formulas.cell(row=row, column=col).value
            if cell.value is None and formula is None:
                continue
            if isinstance(formula, str) and formula.startswith("="):
                rendered = f"{cell.coordinate}={formula}->{cell.value!r}"
            else:
                rendered = f"{cell.coordinate}:{cell.value!r}"
            size += len(rendered.encode("utf-8")) + 3
            if size > MAX_TEXT_BYTES:
                raise ValueError("Te veel tekst.")
            cells.append(rendered)
        if cells:
            yield f"  r{row}: " + " | ".join(cells)


def _extract() -> str:
    # -I negeert PYTHONPATH; alleen het vaste bronpad van deze worker wordt toegevoegd.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import openpyxl

    from core.xlsx_limits import MAX_CELLS, MAX_INPUT_BYTES, MAX_TEXT_BYTES, validate_xlsx_bytes

    if not openpyxl.DEFUSEDXML or openpyxl.LXML:
        raise RuntimeError("De beveiligde XML-parser is niet actief.")
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    validate_xlsx_bytes(raw)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=UserWarning)
        values = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, keep_links=False)
        formulas = openpyxl.load_workbook(io.BytesIO(raw), data_only=False, keep_links=False)
    try:
        # Comments kunnen de rechthoek van een sheet uitbreiden zonder veel losse cellen.
        if sum(ws.max_row * ws.max_column for ws in values.worksheets) > MAX_CELLS:
            raise ValueError("Te veel celposities.")
        lines = [f"# Tabs ({len(values.sheetnames)}): {', '.join(values.sheetnames)}"]
        size = len(lines[0].encode("utf-8"))
        for name in values.sheetnames:
            for line in _sheet_lines(name, values[name], formulas[name]):
                size += len(line.encode("utf-8")) + 1
                if size > MAX_TEXT_BYTES:
                    raise ValueError("Te veel tekst.")
                lines.append(line)
        return "\n".join(lines)
    finally:
        values.close()
        formulas.close()


def main() -> None:
    """Vaste JSON-response; geen parserdetails of documentinhoud bij fouten."""
    try:
        _limits()
        text = _extract()
    except Exception:
        # Dit is de procesgrens: ook onbekende parser-/resourcefouten zijn fail-closed.
        print('{"ok":false}')
    else:
        print(json.dumps({"ok": True, "text": text}, ensure_ascii=False))


if __name__ == "__main__":
    main()
