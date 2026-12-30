"""Pure XLSX-preflight; alleen aanroepen binnen het begrensde parserproces."""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from pathlib import PurePosixPath
from xml.etree.ElementTree import ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring, iterparse

MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_MEMBERS = 512
MAX_MEMBER_BYTES = 16 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_SHEETS = 32
MAX_ROWS = 10_000
MAX_COLUMNS = 128
MAX_CELLS = 200_000
MAX_XML_NODES = 500_000
MAX_XML_DEPTH = 64
MAX_TEXT_BYTES = 2 * 1024 * 1024
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_DOCUMENT_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_COORDINATE = re.compile(r"([A-Za-z]{1,3})([1-9][0-9]{0,6})\Z")


class XlsxError(ValueError):
    """Ongeldige of te omvangrijke Excel-invoer, met een vaste veilige fouttekst."""


def _reject() -> None:
    raise XlsxError("Excelbestand is ongeldig of te omvangrijk. Gebruik een kleiner .xlsx-bestand.")


def _coordinate(value: str) -> tuple[int, int]:
    match = _COORDINATE.fullmatch(value)
    if match is None:
        _reject()
    assert match is not None
    column = 0
    for char in match[1].upper():
        column = column * 26 + ord(char) - ord("A") + 1
    row = int(match[2])
    if row > MAX_ROWS or column > MAX_COLUMNS:
        _reject()
    return row, column


def _range(value: str) -> tuple[int, int, int]:
    endpoints = value.split(":")
    if len(endpoints) not in (1, 2):
        _reject()
    first = _coordinate(endpoints[0])
    last = _coordinate(endpoints[-1])
    if first[0] > last[0] or first[1] > last[1]:
        _reject()
    return last[0], last[1], (last[0] - first[0] + 1) * (last[1] - first[1] + 1)


def _xml_extent(raw: bytes) -> tuple[int, int, int, str]:
    """Parse zonder DTD/entities; begrens ook objectgroei vóór openpyxl."""
    nodes = depth = sheets = rows = columns = merged = 0
    parents: list[str] = []
    root_tag = ""
    events = iterparse(io.BytesIO(raw), events=("start", "end"), forbid_dtd=True)
    for event, element in events:
        if event == "end":
            depth -= 1
            parents.pop()
            element.clear()
            continue
        depth += 1
        nodes += 1
        if nodes > MAX_XML_NODES or depth > MAX_XML_DEPTH:
            _reject()
        tag = element.tag
        if not root_tag:
            root_tag = tag
        # openpyxl behandelt ieder direct row-kind als cel, ook vreemde tags.
        if parents and parents[-1] == _MAIN + "row" and tag != _MAIN + "c":
            _reject()
        parents.append(tag)
        if tag == _MAIN + "sheet":
            sheets += 1
        elif tag == _MAIN + "row":
            value = element.get("r", "1")
            if not value.isdecimal() or len(value) > 7 or not 1 <= int(value) <= MAX_ROWS:
                _reject()
            rows = max(rows, int(value))
        elif tag == _MAIN + "c":
            row, column = _coordinate(element.get("r", ""))
            rows, columns = max(rows, row), max(columns, column)
        elif tag in (
            _MAIN + "dimension",
            _MAIN + "mergeCell",
            _MAIN + "hyperlink",
            _MAIN + "comment",
        ):
            row, column, area = _range(element.get("ref", ""))
            rows, columns = max(rows, row), max(columns, column)
            if tag == _MAIN + "mergeCell":
                merged += area
        if sheets > MAX_SHEETS or merged > MAX_CELLS or rows * columns > MAX_CELLS:
            _reject()
    return sheets, rows * columns, nodes, root_tag


def _xml_member(name: str, raw: bytes) -> bool:
    # XML-partnamen kunnen via relationships ook een andere extensie krijgen.
    prefix = raw.lstrip()[:4]
    return name.lower().endswith((".xml", ".rels", ".vml")) or prefix.startswith(
        (b"<", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff", b"\x00<", b"\x00\x00\x00<")
    )


def validate_xlsx_bytes(raw: bytes) -> None:
    """Controleer echte ZIP-/XML-inhoud vóór workbookallocatie, zonder bestanden uit te pakken."""
    # audit: geen gebruikersactie - pure inhoudsvalidatie, geen opslag of side-effects.
    if not raw or len(raw) > MAX_INPUT_BYTES:
        _reject()
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            _validate_archive(archive)
    except (zipfile.BadZipFile, OSError, RuntimeError, ParseError, DefusedXmlException) as exc:
        raise XlsxError("Excelbestand is beschadigd of bevat verboden XML-inhoud.") from exc


def _validate_archive(archive: zipfile.ZipFile) -> None:
    members = archive.infolist()
    if len(members) > MAX_MEMBERS:
        _reject()
    names: set[str] = set()
    roots: dict[str, str] = {}
    manifests: dict[str, bytes] = {}
    comment_targets: set[str] = set()
    declared = expanded = sheets = cells = nodes = 0
    for member in members:
        name = member.filename
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in name
            or name.casefold() in names
            or member.flag_bits & 1
            or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            or member.file_size > MAX_MEMBER_BYTES
        ):
            _reject()
        names.add(name.casefold())
        declared += member.file_size
        if declared > MAX_EXPANDED_BYTES:
            _reject()
        with archive.open(member) as source:
            raw = source.read(MAX_MEMBER_BYTES + 1)
        expanded += len(raw)
        if len(raw) > MAX_MEMBER_BYTES or expanded > MAX_EXPANDED_BYTES:
            _reject()
        if _xml_member(name, raw):
            member_sheets, area, member_nodes, root_tag = _xml_extent(raw)
            roots[name] = root_tag
            if name in ("xl/workbook.xml", "xl/_rels/workbook.xml.rels"):
                manifests[name] = raw
            if name.endswith(".rels"):
                _unique_comment_targets(name, raw, comment_targets)
            sheets, cells, nodes = sheets + member_sheets, cells + area, nodes + member_nodes
            if sheets > MAX_SHEETS or cells > MAX_CELLS or nodes > MAX_XML_NODES:
                _reject()
    if not {"[content_types].xml", "_rels/.rels", "xl/workbook.xml"}.issubset(names):
        _reject()
    _validate_sheet_targets(manifests, roots)


def _unique_comment_targets(name: str, raw: bytes, seen: set[str]) -> None:
    """Een commentpart mag het allocatiebudget niet op meerdere sheets hergebruiken."""
    root = fromstring(raw, forbid_dtd=True)
    base = str(PurePosixPath(name).parent.parent)
    for relation in root:
        if relation.get("Type", "").endswith("/comments"):
            target = posixpath.normpath(posixpath.join(base, relation.get("Target", ""))).lstrip(
                "/"
            )
            if target in seen or relation.get("TargetMode", "Internal") != "Internal":
                _reject()
            seen.add(target)


def _validate_sheet_targets(manifests: dict[str, bytes], roots: dict[str, str]) -> None:
    """Tel ieder werkblad eenmaal; geen aliassen die het celbudget vermenigvuldigen."""
    if len(manifests) != 2 or roots.get("xl/workbook.xml") != _MAIN + "workbook":
        _reject()
    relations = fromstring(manifests["xl/_rels/workbook.xml.rels"], forbid_dtd=True)
    targets: dict[str, str] = {}
    for relation in relations:
        key = relation.get("Id", "")
        if relation.tag != _PACKAGE_REL + "Relationship" or not key or key in targets:
            _reject()
        target = relation.get("Target", "")
        targets[key] = ""  # ook dubbele niet-worksheet-IDs weigeren
        if relation.get("Type", "").endswith("/worksheet"):
            if relation.get("TargetMode", "Internal") != "Internal" or "\\" in target:
                _reject()
            targets[key] = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
    workbook = fromstring(manifests["xl/workbook.xml"], forbid_dtd=True)
    sheets = workbook.find(_MAIN + "sheets")
    if sheets is None or not 1 <= len(sheets) <= MAX_SHEETS:
        _reject()
    seen: set[str] = set()
    for sheet in sheets:
        target = targets.get(sheet.get(_DOCUMENT_REL + "id", ""), "")
        if (
            sheet.tag != _MAIN + "sheet"
            or target in seen
            or roots.get(target) != _MAIN + "worksheet"
        ):
            _reject()
        seen.add(target)
