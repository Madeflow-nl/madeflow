"""Adaptercontract voor deterministische BakteamROOD-scanners."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from audit_checks.bakteamrood_runner import RunnerError, ScannerSpec, run_scanners


class BakteamRoodScannerAdapterTests(SimpleTestCase):
    def _run(
        self,
        workspace: Path,
        *scanners: ScannerSpec,
        allow_network: bool = False,
    ) -> tuple[int, dict[str, object]]:
        code = run_scanners(
            workspace=workspace,
            output_root=workspace / "audit_results" / "bakteamrood",
            run_id="adapter-run",
            scanners=list(scanners),
            timeout=0.1,
            allow_network=allow_network,
        )
        report = json.loads(
            (workspace / "audit_results" / "bakteamrood" / "adapter-run" / "report.json").read_text(
                encoding="utf-8"
            )
        )
        return code, report

    def _scanner(
        self,
        source: str,
        *,
        output_format: str = "text",
        finding_exit_codes: tuple[int, ...] = (),
        network_required: bool = False,
    ) -> ScannerSpec:
        return ScannerSpec(
            "fake",
            [sys.executable, "-c", source],
            version_command=[sys.executable, "-c", "print('fake 1.2.3')"],
            scope=("repository", "worktree"),
            output_format=output_format,
            finding_exit_codes=finding_exit_codes,
            network_required=network_required,
        )

    def test_succes_legt_versie_scope_duur_en_uitkomst_vast(self) -> None:
        with TemporaryDirectory() as raw:
            code, report = self._run(Path(raw), self._scanner("print('schoon')"))

        result = report["scanners"][0]  # type: ignore[index]
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["version"], "fake 1.2.3")
        self.assertEqual(result["scope"], ["repository", "worktree"])
        self.assertGreaterEqual(result["duration_ms"], 0)

    def test_finding_exitcode_is_complete_coverage_met_findings(self) -> None:
        with TemporaryDirectory() as raw:
            scanner = self._scanner(
                "print('finding'); raise SystemExit(1)", finding_exit_codes=(1,)
            )
            code, report = self._run(Path(raw), scanner)

        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "COMPLETE")
        self.assertEqual(report["scanners"][0]["status"], "FINDINGS")  # type: ignore[index]

    def test_ontbrekend_versiecommando_is_incomplete(self) -> None:
        with TemporaryDirectory() as raw:
            scanner = ScannerSpec(
                "missing",
                [sys.executable, "-c", "print('mag niet draaien')"],
                version_command=["zeker-geen-bestaand-versiecommando-btr"],
            )
            code, report = self._run(Path(raw), scanner)

        self.assertEqual(code, 2)
        self.assertEqual(report["scanners"][0]["status"], "MISSING")  # type: ignore[index]

    def test_timeout_is_incomplete(self) -> None:
        with TemporaryDirectory() as raw:
            code, report = self._run(Path(raw), self._scanner("import time; time.sleep(1)"))

        self.assertEqual(code, 2)
        self.assertEqual(report["scanners"][0]["status"], "TIMEOUT")  # type: ignore[index]

    def test_malformed_json_is_incomplete(self) -> None:
        with TemporaryDirectory() as raw:
            code, report = self._run(
                Path(raw), self._scanner("print('geen json')", output_format="json")
            )

        self.assertEqual(code, 2)
        self.assertEqual(report["scanners"][0]["status"], "MALFORMED")  # type: ignore[index]

    def test_dubbele_scanner_wordt_voor_uitvoering_geweigerd(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            marker = workspace / "gestart"
            scanner = ScannerSpec(
                "dubbel",
                [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"],
            )
            with self.assertRaises(RunnerError):
                self._run(workspace, scanner, scanner)
            self.assertFalse(marker.exists())

    def test_netwerkscanner_vereist_opt_in(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            marker = workspace / "netwerk"
            scanner = self._scanner(f"open({str(marker)!r}, 'w').close()", network_required=True)

            code, report = self._run(workspace, scanner)

            self.assertEqual(code, 2)
            self.assertEqual(
                report["scanners"][0]["status"],  # type: ignore[index]
                "NETWORK_OPT_IN_REQUIRED",
            )
            self.assertFalse(marker.exists())

    def test_netwerkscanner_draait_na_expliciete_opt_in(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            marker = workspace / "netwerk"
            scanner = self._scanner(f"open({str(marker)!r}, 'w').close()", network_required=True)

            code, _ = self._run(workspace, scanner, allow_network=True)

            self.assertEqual(code, 0)
            self.assertTrue(marker.exists())

    def test_overgeslagen_verplichte_scanner_houdt_coverage_incomplete(self) -> None:
        with TemporaryDirectory() as raw:
            workspace = Path(raw)
            code = run_scanners(
                workspace=workspace,
                output_root=workspace / "audit_results" / "bakteamrood",
                run_id="adapter-run",
                scanners=[self._scanner("print('schoon')")],
                timeout=0.1,
                omitted_required=("niet_geselecteerd",),
            )
            report = json.loads(
                (
                    workspace / "audit_results" / "bakteamrood" / "adapter-run" / "report.json"
                ).read_text(encoding="utf-8")
            )

        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["omitted_required_scanners"], ["niet_geselecteerd"])
