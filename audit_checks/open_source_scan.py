"""Scan-ondersteunde beoordeling van eigen broncode voor de open-source-selectie (blok B).

Leest blobs uit één vastgelegde commit, nooit de werkmap. Een bestand zonder treffers mag
met `--schrijf` als reviewed/retain in het register; elk bestand met een treffer blijft
staan voor handwerk. Meldingen noemen alleen pad en soort treffer, nooit de gevonden waarde.
De privé-zoektermen staan buiten Git; hun sha256 gaat als bewijs het register in.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from audit_checks.open_source_inventory import _git, classify
from audit_checks.publication_guard import LEDGER, _catalog, _tree

VERSION = 3
DENYLIST = Path("audit_results/open-source-denylist.txt")
EMAIL = re.compile(r"[\w.+-]+@((?:[\w-]+\.)+[a-z]{2,})", re.I)
SAFE_DOMAIN = re.compile(
    r"(^|\.)(example(\.(com|org|net|nl))?|test|invalid|localhost|local)$", re.I
)
PATTERNS = {
    "telefoon": re.compile(r"(?<![\w.])(?:\+31|0031|0)[ -]?[1-9](?:[ -]?\d){8}(?!\d)"),
    "iban": re.compile(r"\b[A-Z]{2}\d{2}[A-Z]{4}\d{10}\b"),
    "sleutel": re.compile(
        r"(live_[A-Za-z0-9]{20,}|sk_live_\w{10,}|AKIA[0-9A-Z]{16}|ghp_\w{30,}|xox[bp]-[\w-]{10,}"
        r"|-----BEGIN [A-Z ]*PRIVATE KEY)"
    ),
    "ip": re.compile(
        r"(?<![\w.])(?!127\.0\.0\.1|0\.0\.0\.0|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.)"
        r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(?![\w.])"
    ),
    "licentiekop": re.compile(
        r"copyright \(c\)|@license|spdx-license-identifier|licensed under|permission is hereby granted",
        re.I,
    ),
}
# Bekende voorbeeldwaarden die geen persoon of organisatie aanwijzen.
SAFE_VALUES = {"NL91ABNA0417164300", "NL02ABNA0123456789", "NL20INGB0001234567"}


# Generieke woorddomeinen uit testdata: wijzen geen persoon of organisatie aan (v2).
GENERIC_DOMAINS = frozenset(
    {
        "test.nl", "test.com", "klant.nl", "mail.nl", "email.nl", "voorbeeld.nl",
        "voorbeeld.com", "bakker.nl", "bakkerij.nl", "boer.nl", "testbakkerij.nl",
        "anderbakkerij.nl", "nieuw.nl", "alfa.nl", "bravo.nl", "evil.nl", "evil.com",
        "beispiel.de", "mollie.dev", "sentry.io", "madeflow.nl",
    }
)  # fmt: skip
# Publieke resolvers en het documentatieadres van example.com.
WELL_KNOWN_IPS = frozenset({"1.1.1.1", "8.8.8.8", "8.8.4.4", "9.9.9.9", "93.184.216.34"})


def _safe_domain(domain: str) -> bool:
    """Voorbeeld- of generieke woorddomeinen, of een label van één letter (a@b.nl)."""
    domain = domain.lower()
    return (
        bool(SAFE_DOMAIN.search(domain))
        or any(len(part) == 1 for part in domain.split(".")[:-1])
        or any(domain == g or domain.endswith("." + g) for g in GENERIC_DOMAINS)
    )


def _safe_ip(value: str) -> bool:
    """Privé-, documentatie- en bekende publieke adressen, of kleine nepadressen (1.2.3.4)."""
    octets = [int(part) for part in value.split(".")]
    a, b = octets[0], octets[1]
    return (
        any(o > 255 for o in octets)  # geen IP-adres, bv. getallen in een SVG-pad
        or any(len(p) > 1 and p.startswith("0") for p in value.split("."))
        or value in WELL_KNOWN_IPS
        or (a, b, octets[2]) == (93, 184, 216)
        or (a, b) == (169, 254)
        or a >= 224
        or all(o < 10 for o in octets)
        or a in (10, 127)
        or (a == 172 and 16 <= b <= 31)
        or (a, b) == (192, 168)
    )


def _safe_value(value: str, kind: str = "") -> bool:
    if kind == "ip":
        return _safe_ip(value)
    if kind == "iban" and value[2:4] == "00":
        return True  # controlegetal 00 bestaat niet: altijd een nepnummer
    digits = re.sub(r"[ -]", "", value)
    if digits in SAFE_VALUES or any(s in digits for s in ("1234567", "87654321", "98765432")):
        return True
    # Nepnummers als 0611111111 of 010-0000000: hooguit drie verschillende cijfers na het netnummer.
    return kind == "telefoon" and len(set(digits[-8:])) <= 3


def load_terms(path: Path) -> tuple[list[str], str]:
    raw = path.read_bytes()
    terms = [
        line.strip().casefold()
        for line in raw.decode("utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not terms:
        raise ValueError("Lege zoektermenlijst.")
    return terms, hashlib.sha256(raw).hexdigest()


def scan(content: bytes, terms: list[str]) -> list[str]:
    """Soorten treffers in één bestand, gesorteerd; leeg = schoon."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return ["binair"]
    hits = set()
    # Witruimte samenvouwen: een naam over twee regels ("Het Lage\nWoud") telt ook (v3).
    lowered = re.sub(r"\s+", " ", text.casefold())
    if any(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", lowered) for t in terms):
        hits.add("zoekterm")
    if any(not _safe_domain(m.group(1)) for m in EMAIL.finditer(text)):
        hits.add("email")
    for name, pattern in PATTERNS.items():
        if any(not _safe_value(m.group(0), name) for m in pattern.finditer(text)):
            hits.add(name)
    return sorted(hits)


def candidates(
    records: dict[str, dict[str, Any]],
    files: dict[str, tuple[str, str]],
    prefixes: list[str],
    kinds: frozenset[str] = frozenset({"source"}),
) -> list[str]:
    """Bestanden van de gevraagde soort onder de prefixen, nog niet (geldig) beoordeeld en zonder adapt/exclude."""
    result = []
    for path, (mode, _) in sorted(files.items()):
        if not any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes):
            continue
        kind, why = classify(path, mode)
        record = records.get(path)
        if kind == "exclude" or why not in kinds:
            continue
        if record is not None and (
            record["decision"] != "retain" or record["review"] == "reviewed"
        ):
            continue
        result.append(path)
    return result


KIND_LABEL = {
    "source": "Eigen broncode",
    "documentation": "Eigen documentatie",
    "data-migrations": "Eigen migratie, alleen schema (geen RunPython/RunSQL)",
}
# Een migratie die data schrijft kan echte waarden bevatten die geen zoekterm raakt
# (prijzen, productnamen, teksten): die blijft altijd handwerk.
DATA_OPS = re.compile(rb"\b(RunPython|RunSQL)\b")


def scan_kind(content: bytes, terms: list[str], why: str) -> list[str]:
    """`scan` plus de soortregel: een migratie met dataoperatie is nooit vanzelf schoon."""
    hits = scan(content, terms)
    if why == "data-migrations" and DATA_OPS.search(content):
        hits = sorted({*hits, "datamigratie"})
    return hits


def _record(path: str, mode: str, oid: str, digest: str, why: str = "source") -> dict[str, Any]:
    return {
        "path": path,
        "blob": oid,
        "mode": mode,
        "review": "reviewed",
        "decision": "retain",
        "reason": f"{KIND_LABEL[why]}; scan-ondersteunde beoordeling zonder treffers (blok B).",
        "checks": {
            "privacy": f"open_source_scan v{VERSION}: 0 treffers; zoektermen sha256 {digest[:16]}",
            "rights": "Eigen werk (alle commits door de eigenaar); AGPL-3.0-or-later; geen licentiekop",
            "configuration": f"open_source_scan v{VERSION}: geen sleutel, IP, e-mail of telefoon",
        },
    }


def write_ledger(ledger: Path, new: list[dict[str, Any]]) -> None:
    """Vervang/voeg regels in, één entry per regel en gesorteerd, zoals het register al is."""
    data = json.loads(ledger.read_bytes())
    entries = {e["path"]: e for e in data["entries"]}
    entries.update({e["path"]: e for e in new})
    lines = [
        "    " + json.dumps(entries[p], ensure_ascii=False, separators=(", ", ": "))
        for p in sorted(entries)
    ]
    head = (
        "{\n"
        f'  "schema_version": {json.dumps(data["schema_version"])},\n'
        f'  "project_license": {json.dumps(data["project_license"])},\n'
        '  "entries": [\n'
    )
    ledger.write_text(head + ",\n".join(lines) + "\n  ]\n}\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--commit", required=True, metavar="VOLLEDIGE_COMMIT_ID")
    parser.add_argument("--zoektermen", type=Path, default=DENYLIST)
    parser.add_argument("--schrijf", action="store_true", help="schone bestanden in het register")
    parser.add_argument(
        "--soort", choices=sorted(KIND_LABEL), default="source", help="bestandssoort uit de triage"
    )
    parser.add_argument("prefix", nargs="+")
    args = parser.parse_args(argv)
    repo = Path(_git(args.repo, "rev-parse", "--show-toplevel").decode().strip())
    terms, digest = load_terms(repo / args.zoektermen)
    files = _tree(repo, args.commit)
    _, records = _catalog(repo, files)
    clean, flagged = [], []
    for path in candidates(records, files, args.prefix, frozenset({args.soort})):
        mode, oid = files[path]
        hits = scan_kind(_git(repo, "cat-file", "blob", oid), terms, args.soort)
        if hits:
            flagged.append((path, hits))
        else:
            clean.append(_record(path, mode, oid, digest, args.soort))
    for path, hits in flagged:
        print(f"treffer: {path}: {', '.join(hits)}")
    print(f"open-source-scan: {len(clean)} schoon, {len(flagged)} met treffers.")
    if args.schrijf and clean:
        write_ledger(repo / LEDGER, clean)
        print(f"open-source-scan: {len(clean)} registerregels geschreven; dit is geen publicatie.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
