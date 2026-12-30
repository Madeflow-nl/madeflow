"""Deterministische, fail-closed runner voor lokale BakteamROOD-scanners."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

SAFE_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")
BAKTEAMROOD_MODES = ("diff", "incident", "pre-release", "repo")
SENSITIVE = re.compile(
    r"(?i)((?:api[_-]?key|password|authorization)\s*[:=]\s*)\S+|"
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"
)


class RunnerError(ValueError):
    """Onveilige of ongeldige runnerconfiguratie."""


@dataclass(frozen=True)
class ScannerSpec:
    id: str
    command: list[str]
    version_command: list[str] | None = None
    scope: tuple[str, ...] = ("worktree",)
    output_format: str = "text"
    finding_exit_codes: tuple[int, ...] = ()
    network_required: bool = False


@dataclass(frozen=True)
class ScannerResult:
    id: str
    status: str
    returncode: int | None
    stdout: str
    stderr: str
    version: str
    scope: tuple[str, ...]
    duration_ms: int


def run_scanners(
    *,
    workspace: Path,
    output_root: Path,
    run_id: str,
    scanners: list[ScannerSpec],
    timeout: float,
    allow_network: bool = False,
    omitted_required: tuple[str, ...] = (),
    mode: str = "repo",
    comparison_base: str | None = None,
) -> int:
    """Draai alle scanners en publiceer pas na consolidatie een complete runmap."""
    workspace = workspace.resolve()
    _validate_output_root(workspace, output_root)
    _validate_run_request(run_id, scanners, timeout, omitted_required, mode, comparison_base)

    final = output_root / run_id
    if final.exists():
        raise RunnerError("Run-id bestaat al.")
    output_root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{run_id}.", dir=output_root))

    try:
        results = [_run_scanner(scanner, workspace, timeout, allow_network) for scanner in scanners]
        complete = {"COMPLETE", "FINDINGS"}
        status = (
            "COMPLETE"
            if not omitted_required and all(item.status in complete for item in results)
            else "INCOMPLETE"
        )
        metadata = _git_metadata(workspace)
        metadata.update({"mode": mode, "comparison_base": comparison_base or "none"})
        report: dict[str, Any] = {
            "version": 1,
            "run_id": run_id,
            "status": status,
            "metadata": metadata,
            "created_at": datetime.now(UTC).isoformat(),
            "scanners": [asdict(item) for item in results],
            "omitted_required_scanners": sorted(omitted_required),
        }
        _atomic_json(temporary / "report.json", report)
        os.replace(temporary, final)
        _atomic_json(output_root / "latest.json", {"run_id": run_id, "status": status})
    except Exception:
        _remove_private_runmap(temporary)
        raise
    if status == "INCOMPLETE":
        return 2
    return 1 if any(item.status == "FINDINGS" for item in results) else 0


def _validate_output_root(workspace: Path, output_root: Path) -> None:
    expected = workspace / "audit_results" / "bakteamrood"
    normalized = output_root.parent.resolve() / output_root.name
    if normalized != expected or output_root.is_symlink():
        raise RunnerError("Outputpad mag geen symlink buiten de worktree zijn.")


def _validate_run_request(
    run_id: str,
    scanners: list[ScannerSpec],
    timeout: float,
    omitted_required: tuple[str, ...],
    mode: str,
    comparison_base: str | None,
) -> None:
    _validate_id(run_id, "run-id")
    if timeout <= 0:
        raise RunnerError("Timeout moet positief zijn.")
    if mode not in BAKTEAMROOD_MODES:
        raise RunnerError("Onbekende scanmodus.")
    if mode in {"diff", "pre-release"} and not comparison_base:
        raise RunnerError("Deze scanmodus vereist een vergelijkingsbasis.")
    for scanner in scanners:
        _validate_scanner(scanner)
    for scanner_id in omitted_required:
        _validate_id(scanner_id, "overgeslagen scanner-id")
    scanner_ids = [scanner.id for scanner in scanners]
    if len(set(scanner_ids)) != len(scanner_ids):
        raise RunnerError("Iedere scanner mag maximaal eenmaal voorkomen.")
    if set(omitted_required) & set(scanner_ids):
        raise RunnerError("Een scanner kan niet uitgevoerd en overgeslagen zijn.")


def _validate_id(value: str, label: str) -> None:
    if not SAFE_ID.fullmatch(value):
        raise RunnerError(f"Ongeldige {label}.")


def _validate_scanner(scanner: ScannerSpec) -> None:
    _validate_id(scanner.id, "scanner-id")
    if not scanner.command or any(not isinstance(arg, str) or not arg for arg in scanner.command):
        raise RunnerError("Scannercommando moet een niet-lege argumentlijst zijn.")
    if scanner.output_format not in {"text", "json"}:
        raise RunnerError("Scanneroutput moet text of json zijn.")
    if scanner.version_command is not None and (
        not scanner.version_command
        or any(not isinstance(arg, str) or not arg for arg in scanner.version_command)
    ):
        raise RunnerError("Versiecommando moet een niet-lege argumentlijst zijn.")
    if not scanner.scope or any(not isinstance(item, str) or not item for item in scanner.scope):
        raise RunnerError("Scannerscope moet minimaal een geldig label bevatten.")
    if any(not isinstance(code, int) or code <= 0 for code in scanner.finding_exit_codes):
        raise RunnerError("Finding-exitcodes moeten positieve integers zijn.")


def _run_scanner(
    scanner: ScannerSpec, workspace: Path, timeout: float, allow_network: bool
) -> ScannerResult:
    started = time.monotonic()
    if scanner.network_required and not allow_network:
        return _result(scanner, "NETWORK_OPT_IN_REQUIRED", None, "", "", "not-run", started)
    version = _scanner_version(scanner, workspace, timeout)
    if version is None:
        return _result(scanner, "MISSING", None, "", "versiecommando ontbreekt", "unknown", started)
    try:
        completed = subprocess.run(  # noqa: S603 - argumentlijst, geen shell
            scanner.command,
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return _result(scanner, "MISSING", None, "", "commando ontbreekt", version, started)
    except subprocess.TimeoutExpired as exc:
        return _result(
            scanner,
            "TIMEOUT",
            None,
            redact_output(_text(exc.stdout)),
            redact_output(_text(exc.stderr)),
            version,
            started,
        )
    stdout = redact_output(completed.stdout)
    stderr = redact_output(completed.stderr)
    if scanner.output_format == "json":
        try:
            json.loads(stdout)
        except json.JSONDecodeError:
            return _result(
                scanner, "MALFORMED", completed.returncode, stdout, stderr, version, started
            )
    if completed.returncode == 0:
        status = "COMPLETE"
    elif completed.returncode in scanner.finding_exit_codes:
        status = "FINDINGS"
    else:
        status = "FAILED"
    return _result(
        scanner,
        status,
        completed.returncode,
        stdout,
        stderr,
        version,
        started,
    )


def _scanner_version(scanner: ScannerSpec, workspace: Path, timeout: float) -> str | None:
    if scanner.version_command is None:
        return "unspecified"
    try:
        result = subprocess.run(  # noqa: S603 - vaste adapter-argv, geen shell
            scanner.version_command,
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return redact_output((result.stdout or result.stderr).strip())[:200] or "unknown"


def _result(
    scanner: ScannerSpec,
    status: str,
    returncode: int | None,
    stdout: str,
    stderr: str,
    version: str,
    started: float,
) -> ScannerResult:
    return ScannerResult(
        scanner.id,
        status,
        returncode,
        stdout,
        stderr,
        version,
        scanner.scope,
        round((time.monotonic() - started) * 1000),
    )


def _git_metadata(workspace: Path) -> dict[str, str]:
    return {
        "worktree": str(workspace),
        "branch": _git_value(workspace, "branch", "--show-current"),
        "commit": _git_value(workspace, "rev-parse", "HEAD"),
    }


def _git_value(workspace: Path, *args: str) -> str:
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        result = subprocess.run(  # noqa: S603 - vaste git executable en argumenten
            [git, *args],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "unknown"
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def redact_output(value: str) -> str:
    def replace(match: re.Match[str]) -> str:
        prefix = match.group(1) or ""
        return f"{prefix}[REDACTED]"

    return SENSITIVE.sub(replace, value)


def _text(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _remove_private_runmap(path: Path) -> None:
    if not path.exists() or path.is_symlink():
        return
    for child in path.iterdir():
        if child.is_file() and not child.is_symlink():
            child.unlink()
    path.rmdir()


def _manifest_scanners(
    workspace: Path, selected: set[str]
) -> tuple[list[ScannerSpec], tuple[str, ...]]:
    manifest_path = workspace / "docs" / "werkwijze" / "bakteamrood" / "COVERAGE.yml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    rows = manifest.get("scanners") if isinstance(manifest, dict) else None
    if not isinstance(rows, list):
        raise RunnerError("Coverage-manifest is onleesbaar.")
    known = {str(row.get("id")): row for row in rows if isinstance(row, dict)}
    unknown = selected - known.keys()
    if unknown:
        raise RunnerError("Onbekende scanner-id.")
    chosen = selected or set(known)
    scanners: list[ScannerSpec] = []
    for scanner_id in sorted(chosen):
        row = known[scanner_id]
        command = row.get("command")
        version_command = row.get("version_command")
        scanners.append(
            ScannerSpec(
                scanner_id,
                command if isinstance(command, list) else [],
                version_command if isinstance(version_command, list) else [],
                tuple(row.get("environments") or ()),
                str(row.get("output_format") or ""),
                tuple(row.get("finding_exit_codes") or ()),
                row.get("network_required") is True,
            )
        )
    required = {
        str(row.get("id")) for row in rows if isinstance(row, dict) and row.get("required") is True
    }
    return scanners, tuple(sorted(required - chosen))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draai lokale BakteamROOD-scanners fail-closed.")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--run-id", default=datetime.now(UTC).strftime("run-%Y%m%d-%H%M%S"))
    parser.add_argument("--scanner", action="append", default=[])
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument("--mode", choices=BAKTEAMROOD_MODES, default="repo")
    parser.add_argument("--comparison-base")
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    try:
        scanners, omitted_required = _manifest_scanners(workspace, set(args.scanner))
        return run_scanners(
            workspace=workspace,
            output_root=workspace / "audit_results" / "bakteamrood",
            run_id=args.run_id,
            scanners=scanners,
            timeout=args.timeout,
            allow_network=args.allow_network,
            omitted_required=omitted_required,
            mode=args.mode,
            comparison_base=args.comparison_base,
        )
    except (OSError, RunnerError, yaml.YAMLError) as exc:
        sys.stderr.write(f"bakteamrood-runner: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
