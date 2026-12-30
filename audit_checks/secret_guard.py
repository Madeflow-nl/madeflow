"""Fail-closed secretguard voor door pre-commit aangeleverde tekstbestanden.

De scanner toont nooit een gevonden waarde. Uitvoer bevat alleen bestand, regel en
patroontype. Pre-commit bepaalt de scope: staged bestanden bij een lokale commit en
alle tracked tekstbestanden bij ``pre-commit run --all-files``.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ALLOW_MARKER = "secretguard: allow-synthetic"


@dataclass(frozen=True)
class Pattern:
    name: str
    regex: re.Pattern[str]


PATTERNS = (
    Pattern("mailgun-key", re.compile(r"\bkey-[0-9a-fA-F]{32}\b")),
    Pattern("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    Pattern("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    Pattern("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,255}\b")),
    Pattern("stripe-live-key", re.compile(r"\b[rs]k_live_[A-Za-z0-9]{16,}\b")),
)
HEX_CREDENTIAL = re.compile(r"\b[0-9a-fA-F]{32}\b")
ENV_ASSIGNMENT = re.compile(r"^[A-Z_][A-Z0-9_]*=(.+)$")
ALLOWED_SECRET_FILES = frozenset({".gitkeep", "README.md"})


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    kind: str

    def render(self) -> str:
        return f"secret-guard: {self.path}:{self.line} [{self.kind}]"


def _secrets_tail(path: Path) -> tuple[str, ...] | None:
    try:
        index = path.parts.index("secrets")
    except ValueError:
        return None
    return path.parts[index + 1 :]


def _secret_file_policy(path: Path, lines: list[str]) -> list[Finding]:
    tail = _secrets_tail(path)
    if tail is None:
        return []
    if len(tail) == 1 and path.name in ALLOWED_SECRET_FILES:
        return []
    if len(tail) != 1 or not path.name.endswith(".env.sops"):
        return [Finding(path, 1, "plaintext-secret-file")]

    findings: list[Finding] = []
    for line_number, line in enumerate(lines, start=1):
        assignment = ENV_ASSIGNMENT.match(line)
        if assignment and assignment.group(1).strip() and "ENC[" not in assignment.group(1):
            findings.append(Finding(path, line_number, "unencrypted-sops-value"))
    return findings


def _content_findings(path: Path, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for line_number, line in enumerate(lines, start=1):
        if ALLOW_MARKER in line:
            continue
        for pattern in PATTERNS:
            if pattern.regex.search(line):
                findings.append(Finding(path, line_number, pattern.name))
        lowered = line.casefold()
        if "mailgun" in lowered and "api" in lowered and HEX_CREDENTIAL.search(line):
            findings.append(Finding(path, line_number, "mailgun-api-context"))
    return findings


def scan_file(path: Path) -> tuple[list[Finding], bool]:
    """Geef bevindingen en een scannerfoutvlag, zonder bestandsinhoud terug te geven."""
    try:
        raw = path.read_bytes()
    except OSError:
        return [], True
    if b"\x00" in raw:
        return [], False
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return _secret_file_policy(path, lines) + _content_findings(path, lines), False


def main(argv: list[str]) -> int:
    findings: list[Finding] = []
    scanner_failed = False
    for argument in argv:
        path = Path(argument)
        file_findings, failed = scan_file(path)
        findings.extend(file_findings)
        if failed:
            scanner_failed = True
            sys.stderr.write(f"secret-guard: {path}:0 [scanner-error]\n")

    for finding in findings:
        sys.stdout.write(finding.render() + "\n")
    if findings:
        sys.stdout.write(
            "secret-guard: mogelijke credentials gevonden; waarden zijn geredigeerd.\n"
        )
    return 1 if findings or scanner_failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
