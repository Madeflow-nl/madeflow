"""Metadata van synthetische Git-commits; bewust geen database of externe toegang."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.test import SimpleTestCase

from audit_checks.open_source_inventory import build_inventory, classify, render_inventory

ROOT = Path(__file__).resolve().parent.parent


@skipUnless(
    shutil.which("git"),
    "git ontbreekt (zoals in de runtime-image); deze tests draaien op de ontwikkelmachine",
)
class OpenSourceInventoryTests(SimpleTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="oss_inventory_")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Synthetic test")
        self.git("config", "user.email", "synthetic@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", str(self.repo / "no-hooks"))
        self.marker = "synthetic-content-not-for-output"
        self.write("app/main.py", self.marker)
        self.write("docs/juridisch/uitgaand/example.txt", self.marker)
        self.git("add", "--", "app/main.py", "docs/juridisch/uitgaand/example.txt")
        self.git("commit", "--quiet", "-m", "synthetic baseline")
        self.commit = self.git("rev-parse", "HEAD").strip()

    def git(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603 - vaste git-CLI, synthetische repo
            ["git", "-C", str(self.repo), *args],  # noqa: S607 - git uit de ontwikkelomgeving
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def write(self, path: str, content: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def cli(self, output: Path, commit: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - vaste module, synthetische repo
            [
                sys.executable,
                "-m",
                "audit_checks.open_source_inventory",
                "--repo",
                str(self.repo),
                "--commit",
                commit or self.commit,
                "--output",
                str(output),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_same_commit_has_identical_manifest_bytes(self) -> None:
        first = render_inventory(build_inventory(self.repo, self.commit))
        second = render_inventory(build_inventory(self.repo, self.commit))
        self.assertEqual(first, second)
        data = json.loads(first)
        self.assertEqual(data["source_commit"], self.commit)
        self.assertEqual(data["source_tree"], self.git("rev-parse", "HEAD^{tree}").strip())
        self.assertEqual(data["summary"]["files"], 2)
        self.assertEqual(data["summary"]["bytes"], 2 * len(self.marker))
        self.assertFalse(data["publishable"])

    def test_dirty_untracked_and_later_commits_do_not_change_inventory(self) -> None:
        expected = render_inventory(build_inventory(self.repo, self.commit))
        self.write("app/main.py", "modified")
        self.write("untracked.txt", "untracked")
        self.assertEqual(expected, render_inventory(build_inventory(self.repo, self.commit)))
        self.git("add", "--", "app/main.py")
        self.git("commit", "--quiet", "-m", "later source")
        self.assertEqual(expected, render_inventory(build_inventory(self.repo, self.commit)))

    def test_local_replace_refs_do_not_change_the_pinned_source(self) -> None:
        expected = render_inventory(build_inventory(self.repo, self.commit))
        self.write("app/later.py", "later content")
        self.git("add", "--", "app/later.py")
        self.git("commit", "--quiet", "-m", "replacement source")
        replacement = self.git("rev-parse", "HEAD").strip()
        self.git("update-ref", "refs/replace/" + self.commit, replacement)
        self.assertEqual(expected, render_inventory(build_inventory(self.repo, self.commit)))

    def test_partial_clone_does_not_fetch_missing_blobs(self) -> None:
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
        with patch.dict(os.environ, {"GIT_TRACE2_EVENT": str(trace)}):
            with self.assertRaises(ValueError):
                build_inventory(partial, self.commit)
        self.assertEqual(before, sorted(path.name for path in packs.iterdir()))
        events = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertFalse(
            any(
                event.get("event") == "child_start" and "fetch" in event.get("argv", [])
                for event in events
            )
        )

    def test_real_gitlink_is_excluded_without_traversing_submodule(self) -> None:
        self.git(
            "update-index", "--add", "--cacheinfo", "160000," + self.commit + ",vendor/submodule"
        )
        self.git("commit", "--quiet", "-m", "synthetic submodule")
        data = build_inventory(self.repo, self.git("rev-parse", "HEAD").strip())
        entry = next(item for item in data["entries"] if item["path"] == "vendor/submodule")
        self.assertEqual(entry["status"], "exclude")
        self.assertEqual(entry["mode"], "160000")
        self.assertIsNone(entry["bytes"])

    def test_known_private_paths_are_excluded_with_component_boundaries(self) -> None:
        for path in (
            "secrets/private.env.sops",
            ".env",
            ".env.production",
            ".claude/a.md",
            "docs/mockups/a.html",
            "docs/plans/a.md",
            "nested/db.sqlite3",
        ):
            with self.subTest(path=path):
                self.assertEqual(classify(path, "100644")[0], "exclude")
        for path in ("secrets_extra/code.py", "docs/mockups_extra/readme.md", ".env.example"):
            with self.subTest(path=path):
                self.assertEqual(classify(path, "100644")[0], "review")

    def test_unknown_path_never_becomes_approved(self) -> None:
        self.assertEqual(classify("new-area/unknown.weird", "100644"), ("review", "other"))
        self.assertEqual(classify("app/code.py", "100644"), ("review", "source"))
        self.assertEqual(
            classify("app/migrations/0010_data.py", "100644"), ("review", "data-migrations")
        )
        self.assertEqual(classify("fixtures/demo.json", "100644"), ("review", "data-migrations"))
        self.assertEqual(classify("static/fonts/font.woff2", "100644"), ("review", "assets"))

    def test_nonregular_entries_and_unsafe_paths_are_excluded(self) -> None:
        for mode in ("120000", "160000", "040000", "unexpected"):
            self.assertEqual(classify("app/code.py", mode), ("exclude", "nonregular"))
        for path in ("../outside", "/absolute", "a/../b", "a\\b", "a\nb", "a\tb", "a//b"):
            self.assertEqual(classify(path, "100644"), ("exclude", "unsafe-path"))

    def test_real_symlink_is_recorded_but_never_followed(self) -> None:
        os.symlink("../outside-private", self.repo / "external")
        self.git("add", "--", "external")
        self.git("commit", "--quiet", "-m", "synthetic symlink")
        data = build_inventory(self.repo, self.git("rev-parse", "HEAD").strip())
        entry = next(item for item in data["entries"] if item["path"] == "external")
        self.assertEqual(entry["mode"], "120000")
        self.assertEqual(entry["status"], "exclude")
        self.assertNotIn("outside-private", render_inventory(data))

    def test_only_full_commit_ids_are_accepted(self) -> None:
        tree = self.git("rev-parse", "HEAD^{tree}").strip()
        blob = self.git("rev-parse", "HEAD:app/main.py").strip()
        for value in ("HEAD", self.commit[:8], "--all", "0" * 40, tree, blob):
            with self.subTest(value=value), self.assertRaises(ValueError):
                build_inventory(self.repo, value)

    def test_git_metadata_failure_fails_instead_of_returning_empty_manifest(self) -> None:
        with patch(
            "audit_checks.open_source_inventory._git", side_effect=ValueError("git failure")
        ):
            with self.assertRaises(ValueError):
                build_inventory(self.repo, self.commit)

    def test_cli_prints_counts_and_writes_private_metadata_only(self) -> None:
        output = self.repo / "inventory.json"
        result = self.cli(output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(self.marker, result.stdout + result.stderr + output.read_text())
        self.assertNotIn("example.txt", result.stdout + result.stderr)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        self.assertIn("files=2", result.stdout)

    def test_existing_output_and_symlink_are_preserved(self) -> None:
        existing = self.repo / "keep.txt"
        existing.write_text("keep", encoding="utf-8")
        link = self.repo / "link.json"
        link.symlink_to(existing)
        for output in (existing, link):
            result = self.cli(output)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(existing.read_text(), "keep")
        self.assertTrue(link.is_symlink())

    def test_invalid_source_does_not_create_output(self) -> None:
        output = self.repo / "inventory.json"
        result = self.cli(output, "HEAD")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_unicode_and_newline_paths_stay_escaped_in_json(self) -> None:
        name = "app/één\nregel.py"
        self.write(name, "synthetic")
        self.git("add", "--", name)
        self.git("commit", "--quiet", "-m", "synthetic unusual path")
        data = build_inventory(self.repo, self.git("rev-parse", "HEAD").strip())
        entry = next(item for item in data["entries"] if item["path"] == name)
        self.assertEqual(entry["status"], "exclude")
        self.assertEqual(json.loads(render_inventory(data)), data)
