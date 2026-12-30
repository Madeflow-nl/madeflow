"""Veiligheidscontract van de lokale BakteamROOD-runner."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from django.test import SimpleTestCase

from audit_checks.bakteamrood_runner import RunnerError, ScannerSpec, run_scanners


class BakteamRoodRunnerTests(SimpleTestCase):
    def _run(
        self,
        workspace: Path,
        *specs: ScannerSpec,
        run_id: str = "run-20260903-120000",
        timeout: float = 2,
        allow_network: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        code = run_scanners(
            workspace=workspace,
            output_root=workspace / "audit_results" / "bakteamrood",
            run_id=run_id,
            scanners=list(specs),
            timeout=timeout,
            allow_network=allow_network,
        )
        report = json.loads(
            (workspace / "audit_results" / "bakteamrood" / run_id / "report.json").read_text()
        )
        return code, report

    def test_succes_publiceert_gitmetadata_en_latest_pas_na_report(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            (workspace / ".git").mkdir()
            scanner = ScannerSpec("ok", [sys.executable, "-c", "print('schoon')"])

            code, report = self._run(workspace, scanner)

            self.assertEqual(code, 0)
            self.assertEqual(report["status"], "COMPLETE")
            metadata = report["metadata"]
            self.assertIn("worktree", metadata)
            self.assertIn("branch", metadata)
            self.assertIn("commit", metadata)
            self.assertEqual(metadata["mode"], "repo")
            self.assertEqual(metadata["comparison_base"], "none")
            latest = json.loads(
                (workspace / "audit_results" / "bakteamrood" / "latest.json").read_text()
            )
            self.assertEqual(latest["run_id"], "run-20260903-120000")

    def test_padtraversal_in_run_id_wordt_geweigerd(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            with self.assertRaises(RunnerError):
                self._run(
                    workspace,
                    ScannerSpec("ok", [sys.executable, "-c", "print('ok')"]),
                    run_id="../buiten",
                )

    def test_symlink_output_buiten_workspace_wordt_geweigerd(self) -> None:
        with TemporaryDirectory() as raw, TemporaryDirectory() as outside:
            workspace = Path(raw)
            audit_results = workspace / "audit_results"
            audit_results.mkdir()
            (audit_results / "bakteamrood").symlink_to(Path(outside), target_is_directory=True)
            with self.assertRaises(RunnerError):
                self._run(
                    workspace,
                    ScannerSpec("ok", [sys.executable, "-c", "print('ok')"]),
                )

    def test_timeout_is_incomplete_en_andere_scanner_draait_door(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            # Ruime marge: de timeout geldt per scanner, en onder load (parallelle
            # testrun) kost alleen het opstarten van Python al meer dan 50 ms.
            slow = ScannerSpec("slow", [sys.executable, "-c", "import time; time.sleep(30)"])
            ok = ScannerSpec("ok", [sys.executable, "-c", "print('ok')"])

            code, report = self._run(workspace, slow, ok, timeout=1.0)

            self.assertNotEqual(code, 0)
            self.assertEqual(report["status"], "INCOMPLETE")
            statuses = {item["id"]: item["status"] for item in report["scanners"]}
            self.assertEqual(statuses, {"slow": "TIMEOUT", "ok": "COMPLETE"})

    def test_nonzero_en_ontbrekend_commando_zijn_incomplete(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            failed = ScannerSpec("failed", [sys.executable, "-c", "raise SystemExit(7)"])
            missing = ScannerSpec("missing", ["zeker-geen-bestaand-commando-btr"])

            code, report = self._run(workspace, failed, missing)

            self.assertNotEqual(code, 0)
            statuses = {item["id"]: item["status"] for item in report["scanners"]}
            self.assertEqual(statuses, {"failed": "FAILED", "missing": "MISSING"})

    def test_stdout_en_stderr_worden_voor_opslag_geredigeerd(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            source = "import sys; print('api_key=synthetic-value'); print('person@example.invalid', file=sys.stderr)"
            scanner = ScannerSpec("redact", [sys.executable, "-c", source])

            _, report = self._run(workspace, scanner)

            rendered = json.dumps(report)
            self.assertNotIn("synthetic-value", rendered)
            self.assertNotIn("person@example.invalid", rendered)
            self.assertIn("[REDACTED]", rendered)

    def test_kwaadaardige_scanner_id_wordt_geweigerd_zonder_start(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            with self.assertRaises(RunnerError):
                self._run(workspace, ScannerSpec("ok;touch-pwned", [sys.executable, "-c", "pass"]))
            self.assertFalse((workspace / "pwned").exists())

    def test_bestaand_run_id_blijft_ongewijzigd_en_lekt_geen_tijdelijke_map(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            output_root = workspace / "audit_results" / "bakteamrood"
            existing = output_root / "run-20260903-120000"
            existing.mkdir(parents=True)
            (existing / "report.json").write_text('{"created_at":"oud"}\n')

            with self.assertRaises(RunnerError):
                self._run(workspace, ScannerSpec("ok", [sys.executable, "-c", "print('ok')"]))

            self.assertEqual((existing / "report.json").read_text(), '{"created_at":"oud"}\n')
            self.assertEqual(list(output_root.iterdir()), [existing])

    def test_diff_zonder_vergelijkingsbasis_wordt_geweigerd(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            with self.assertRaises(RunnerError):
                run_scanners(
                    workspace=workspace,
                    output_root=workspace / "audit_results" / "bakteamrood",
                    run_id="diff-zonder-basis",
                    scanners=[ScannerSpec("ok", [sys.executable, "-c", "print('ok')"])],
                    timeout=2,
                    mode="diff",
                )
            self.assertFalse((workspace / "audit_results").exists())
