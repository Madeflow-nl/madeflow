"""Read-only runtime- en backupcontrole voor BakteamROOD."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from requests import RequestException

from payments.btcpay_transport import request as outbound_request
from payments.outbound_url import OutboundUrlError

PROBE_VERSION = "bakteamrood-runtime-probe 1.0"
REQUIRED_HEADERS = {
    "content-security-policy": "aanwezig",
    "referrer-policy": "aanwezig",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY of SAMEORIGIN",
}


class ProbeConfigurationError(ValueError):
    """De probe mist een veilige, eenduidige runtimeconfiguratie."""


@dataclass(frozen=True)
class RuntimeResponse:
    status_code: int
    final_url: str
    headers: Mapping[str, str]


@dataclass(frozen=True)
class Check:
    id: str
    status: str
    detail: str


def fetch_runtime(url: str) -> RuntimeResponse:
    """Haal headers op via het publiek gevalideerde en IP-gepinde transport."""
    try:
        response = outbound_request(
            "GET",
            url,
            timeout=10,
            headers={"User-Agent": PROBE_VERSION},
            stream=True,
        )
    except (OutboundUrlError, RequestException) as exc:
        # Geen exceptiontekst opnemen: Requests kan daarin het doel of
        # transportdetails teruggeven.
        raise ConnectionError("runtime is niet bereikbaar") from exc
    try:
        return RuntimeResponse(response.status_code, response.url, dict(response.headers))
    finally:
        response.close()


def build_report(
    environ: Mapping[str, str],
    *,
    fetcher: Callable[[str], RuntimeResponse] = fetch_runtime,
    now: datetime | None = None,
) -> tuple[dict[str, Any], int]:
    environment = environ.get("BAKTEAMROOD_RUNTIME_ENV", "")
    if environment not in {"feature_server", "production"}:
        raise ProbeConfigurationError("BAKTEAMROOD_RUNTIME_ENV ontbreekt of is ongeldig")
    runtime_url = environ.get("BAKTEAMROOD_RUNTIME_URL", "")
    parsed = urlsplit(runtime_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ProbeConfigurationError(
            "BAKTEAMROOD_RUNTIME_URL moet een HTTPS-URL zonder credentials, query of fragment zijn"
        )

    checks: list[Check] = []
    try:
        response = fetcher(runtime_url)
    except ConnectionError:
        checks.append(Check("runtime_reachable", "finding", "runtime niet bereikbaar"))
    else:
        checks.extend(_response_checks(response))
    checks.extend(_backup_checks(environment, environ, now or datetime.now(UTC)))
    findings = [asdict(check) for check in checks if check.status == "finding"]
    report = {
        "version": 1,
        "environment": environment,
        "target_host": parsed.hostname,
        "checks": [asdict(check) for check in checks],
        "findings": findings,
    }
    return report, 1 if findings else 0


def _response_checks(response: RuntimeResponse) -> list[Check]:
    final_scheme = urlsplit(response.final_url).scheme
    checks = [
        Check(
            "runtime_status",
            "pass" if 200 <= response.status_code < 400 else "finding",
            f"HTTP-status {response.status_code}",
        ),
        Check(
            "runtime_https",
            "pass" if final_scheme == "https" else "finding",
            (
                "eind-URL gebruikt HTTPS"
                if final_scheme == "https"
                else "eind-URL gebruikt geen HTTPS"
            ),
        ),
    ]
    headers = {key.lower(): value for key, value in response.headers.items()}
    for name, expected in REQUIRED_HEADERS.items():
        value = headers.get(name, "")
        valid = bool(value)
        if name == "x-content-type-options":
            valid = value.lower() == "nosniff"
        elif name == "x-frame-options":
            valid = value.upper() in {"DENY", "SAMEORIGIN"}
        checks.append(
            Check(
                f"header_{name}",
                "pass" if valid else "finding",
                f"{name}: {expected}" if valid else f"{name} ontbreekt of is ongeldig",
            )
        )
    hsts = headers.get("strict-transport-security", "")
    checks.append(
        Check(
            "header_strict-transport-security",
            "pass" if hsts else "finding",
            (
                "strict-transport-security: aanwezig"
                if hsts
                else "strict-transport-security ontbreekt"
            ),
        )
    )
    return checks


def _backup_checks(environment: str, environ: Mapping[str, str], now: datetime) -> list[Check]:
    if environment == "feature_server":
        return [Check("backup_freshness", "not_applicable", "feature-server maakt geen backups")]
    if environ.get("BACKUP_MONITOR_ENABLED") != "1":
        return [Check("backup_monitor_enabled", "finding", "backupmonitor staat niet aan")]
    raw_dir = environ.get("BAKTEAMROOD_BACKUP_DIR", "")
    if not raw_dir:
        raise ProbeConfigurationError("BAKTEAMROOD_BACKUP_DIR ontbreekt voor productie")
    backup_dir = Path(raw_dir)
    if not backup_dir.is_absolute():
        raise ProbeConfigurationError("BAKTEAMROOD_BACKUP_DIR moet absoluut zijn")
    if not backup_dir.is_dir():
        return [Check("backup_freshness", "finding", "backupdirectory ontbreekt")]

    dumps = [path for path in backup_dir.glob("dump_*") if path.is_file() and not path.is_symlink()]
    if not dumps:
        return [Check("backup_freshness", "finding", "geen databasedump aanwezig")]
    newest = max(dumps, key=lambda path: path.stat().st_mtime)
    stat = newest.stat()
    try:
        max_age_hours = int(environ.get("BAKTEAMROOD_BACKUP_MAX_AGE_HOURS", "2"))
    except ValueError as exc:
        raise ProbeConfigurationError("BAKTEAMROOD_BACKUP_MAX_AGE_HOURS is ongeldig") from exc
    if max_age_hours <= 0:
        raise ProbeConfigurationError("BAKTEAMROOD_BACKUP_MAX_AGE_HOURS moet positief zijn")
    age_hours = (now.timestamp() - stat.st_mtime) / 3600
    return [
        Check(
            "backup_nonempty",
            "pass" if stat.st_size > 0 else "finding",
            "nieuwste dump is niet leeg" if stat.st_size > 0 else "nieuwste dump is leeg",
        ),
        Check(
            "backup_freshness",
            "pass" if 0 <= age_hours <= max_age_hours else "finding",
            (
                "nieuwste dump valt binnen de versheidsdrempel"
                if 0 <= age_hours <= max_age_hours
                else "nieuwste dump valt buiten de versheidsdrempel"
            ),
        ),
        Check(
            "backup_encrypted",
            "pass" if newest.name.endswith(".age") else "finding",
            (
                "nieuwste dump heeft de age-extensie"
                if newest.name.endswith(".age")
                else "nieuwste dump mist de age-extensie"
            ),
        ),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Probe runtimeconfiguratie read-only.")
    parser.add_argument("--format", choices=("json",), default="json")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args(argv)
    if args.version:
        print(PROBE_VERSION)
        return 0
    try:
        report, returncode = build_report(os.environ)
    except ProbeConfigurationError as exc:
        report = {"version": 1, "status": "incomplete", "error": str(exc)}
        returncode = 2
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return returncode


if __name__ == "__main__":
    raise SystemExit(main())
