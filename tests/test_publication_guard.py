"""Echte Git-index/CI-regressies met uitsluitend synthetische lokale inhoud."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import skipUnless
from unittest.mock import patch

from django.test import SimpleTestCase

from audit_checks.publication_guard import LEDGER

ROOT = Path(__file__).resolve().parent.parent
PRE_COMMIT = Path(sys.executable).with_name("pre-commit")


@skipUnless(
    shutil.which("git"),
    "git ontbreekt (zoals in de runtime-image); deze tests draaien op de ontwikkelmachine",
)
class PublicationGuardTests(SimpleTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="publication_guard_")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "--quiet")
        for key, value in (
            ("user.name", "Synthetic"),
            ("user.email", "test@example.invalid"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", str(self.repo / "no-hooks")),
        ):
            self.git("config", key, value)
        self.write("app.py", "synthetic code")
        self.write("LICENSE", "synthetic license text for this test")
        self.data: dict[str, Any] = {
            "schema_version": 1,
            "project_license": "MIT",
            "entries": [self.record("app.py"), self.record("LICENSE")],
        }
        self.save()
        self.git("add", "--", "app.py", "LICENSE", LEDGER)
        self.git("commit", "--quiet", "-m", "baseline")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603 - synthetische lokale repository
            ["git", "-C", str(self.repo), *args],  # noqa: S607 - lokale git
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def write(self, path: str, value: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")

    def record(self, path: str, review: str = "reviewed") -> dict[str, Any]:
        return {
            "path": path,
            "blob": self.git("hash-object", "--", path).strip(),
            "mode": "100644",
            "review": review,
            "decision": "retain",
            "reason": "synthetic test",
            "checks": {"privacy": "synthetic", "rights": "test", "configuration": "no IO"},
        }

    def save(self) -> None:
        self.write(LEDGER, json.dumps(self.data))

    def cli(
        self, *args: str, refs: tuple[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith("PRE_COMMIT_")}
        if refs:
            env.update(PRE_COMMIT_FROM_REF=refs[0], PRE_COMMIT_TO_REF=refs[1])
        return subprocess.run(  # noqa: S603 - vaste module en lokale fixtures
            [
                sys.executable,
                "-m",
                "audit_checks.publication_guard",
                "--repo",
                str(self.repo),
                *args,
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_unchanged_index_and_complete_synthetic_release_pass(self) -> None:
        self.assertEqual(self.cli().returncode, 0)
        self.assertEqual(self.cli("--release", self.base).returncode, 0)

    def test_first_commit_with_explicit_register_is_supported(self) -> None:
        self.repo = self.repo / "unborn"
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.write("app.py", "synthetic")
        self.write("LICENSE", "synthetic license")
        self.data["entries"] = [self.record("app.py"), self.record("LICENSE")]
        self.save()
        self.git("add", "--", "app.py", "LICENSE", LEDGER)
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unstaged_catalog_cannot_hide_staged_source_change(self) -> None:
        self.write("app.py", "changed")
        self.git("add", "--", "app.py")
        self.data["entries"][0] = self.record("app.py", review="pending")
        self.save()
        self.assertNotEqual(self.cli().returncode, 0)
        self.git("add", "--", LEDGER)
        self.assertEqual(self.cli().returncode, 0)

    def test_removing_review_cannot_hide_changed_source(self) -> None:
        self.write("app.py", "changed")
        self.data["entries"].pop(0)
        self.save()
        self.git("add", "--", "app.py", LEDGER)
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("beoordeling-verdwenen", result.stdout)

    def test_ci_uses_target_tree_and_prior_review_not_current_worktree(self) -> None:
        self.write("app.py", "changed")
        self.data["entries"].pop(0)
        self.save()
        self.git("add", "--", "app.py", LEDGER)
        self.git("commit", "--quiet", "-m", "unsafe fixture")
        target = self.git("rev-parse", "HEAD").strip()
        self.data["entries"].append(self.record("app.py", review="pending"))
        self.save()
        self.git("add", "--", LEDGER)
        result = self.cli(refs=(self.base, target))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("beoordeling-verdwenen", result.stdout)
        self.git("commit", "--quiet", "-m", "explicit pending")
        fixed = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.cli(refs=(self.base, fixed)).returncode, 0)
        self.assertNotEqual(self.cli("--release", fixed).returncode, 0)

    def test_missing_or_invalid_staged_ledger_fails_without_content_echo(self) -> None:
        self.git("rm", "--", LEDGER)
        self.assertNotEqual(self.cli().returncode, 0)
        self.write(LEDGER, "synthetic-sensitive-marker")
        self.git("add", "--", LEDGER)
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("synthetic-sensitive-marker", result.stdout + result.stderr)

    def test_new_database_is_rejected_even_with_an_exclusion_record(self) -> None:
        self.write("backup.sqlite3", "synthetic")
        record = self.record("backup.sqlite3")
        record["decision"] = "exclude"
        self.data["entries"].append(record)
        self.save()
        self.git("add", "--", "backup.sqlite3", LEDGER)
        self.assertIn("nieuw-risicoartefact", self.cli().stdout)

    def test_rename_does_not_inherit_old_review(self) -> None:
        self.git("mv", "app.py", "renamed.py")
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("beoordeling-verouderd", result.stdout)
        self.assertIn("nieuw-bestand-registreren", result.stdout)

    def test_invalid_or_incomplete_ci_refs_fail_closed(self) -> None:
        for refs in ((self.base, ""), ("HEAD", self.base), ("0" * 40, self.base)):
            self.assertNotEqual(self.cli(refs=refs).returncode, 0)

    def test_ci_first_commit_allows_only_canonical_empty_tree_as_base(self) -> None:
        empty = self.git("hash-object", "-t", "tree", os.devnull).strip()
        result = self.cli(refs=(empty, self.base))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tree = self.git("rev-parse", "HEAD^{tree}").strip()
        self.assertNotEqual(self.cli(refs=(tree, self.base)).returncode, 0)
        self.assertNotEqual(self.cli(refs=(self.base, empty)).returncode, 0)

    def test_release_requires_full_commit_and_ignores_staged_repairs(self) -> None:
        self.assertNotEqual(self.cli("--release", "HEAD").returncode, 0)
        self.data["project_license"] = ""
        self.save()
        self.git("add", "--", LEDGER)
        self.git("commit", "--quiet", "-m", "missing license")
        target = self.git("rev-parse", "HEAD").strip()
        self.data["project_license"] = "MIT"
        self.save()
        self.assertNotEqual(self.cli("--release", target).returncode, 0)

    def test_replace_ref_cannot_turn_a_blocked_release_green(self) -> None:
        self.data["project_license"] = ""
        self.save()
        self.git("add", "--", LEDGER)
        self.git("commit", "--quiet", "-m", "blocked release")
        target = self.git("rev-parse", "HEAD").strip()
        self.git("update-ref", "refs/replace/" + target, self.base)
        self.assertNotEqual(self.cli("--release", target).returncode, 0)

    def test_partial_clone_missing_ledger_does_not_fetch(self) -> None:
        self.git("config", "uploadpack.allowFilter", "true")
        partial = self.repo / "partial"
        self.git(
            "clone",
            "--quiet",
            "--filter=blob:none",
            "--no-checkout",
            self.repo.as_uri(),
            str(partial),
        )
        packs = partial / ".git/objects/pack"
        before = sorted(path.name for path in packs.iterdir())
        trace = self.repo / "trace.jsonl"
        self.repo = partial
        with patch.dict(os.environ, {"GIT_TRACE2_EVENT": str(trace)}):
            self.assertNotEqual(self.cli("--release", self.base).returncode, 0)
        self.assertEqual(before, sorted(path.name for path in packs.iterdir()))
        events = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertFalse(
            any(
                event.get("event") == "child_start" and "fetch" in event.get("argv", [])
                for event in events
            )
        )

    @skipUnless(PRE_COMMIT.is_file(), "pre-commit is een ontwikkeltool; aparte hookproef vereist")
    def test_actual_hook_runs_on_binary_only_change(self) -> None:
        intern = (ROOT / "deploy" / "madeflow.mk").is_file()
        if not intern and not (ROOT / ".pre-commit-config.yaml").is_file():
            self.skipTest("hookconfiguratie zit niet in de open versie")
        config = (ROOT / ".pre-commit-config.yaml").read_text()
        self.assertIn("default_stages: [pre-commit, pre-merge-commit]", config)
        block = (
            "      - id: publication-guard"
            + config.split("      - id: publication-guard", 1)[1].split("      - id:", 1)[0]
        )
        self.assertNotIn("types:", block)
        self.assertNotIn("files:", block)
        self.assertIn("always_run: true", block)
        self.assertIn("pass_filenames: false", block)
        self.write("hook.yml", "repos:\n  - repo: local\n    hooks:\n" + block)
        (self.repo / "new.bin").write_bytes(b"\x00\xffsynthetic")
        self.git("add", "--", "new.bin")
        env = {key: value for key, value in os.environ.items() if not key.startswith("PRE_COMMIT_")}
        env.update(
            PYTHONPATH=str(ROOT), PATH=str(PRE_COMMIT.parent) + os.pathsep + env.get("PATH", "")
        )
        for registered in (False, True):
            if registered:
                self.data["entries"].append(self.record("new.bin", review="pending"))
                self.save()
                self.git("add", "--", LEDGER)
            for stage in ("pre-commit", "pre-merge-commit"):
                result = subprocess.run(  # noqa: S603 - lokale hook, synthetische repo
                    [
                        str(PRE_COMMIT),
                        "run",
                        "publication-guard",
                        "--config",
                        "hook.yml",
                        "--hook-stage",
                        stage,
                    ],
                    cwd=self.repo,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if registered:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("nieuw-bestand-registreren", result.stdout + result.stderr)
