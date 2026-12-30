"""Exporteur op een synthetische Git-repo; alleen lokale, verzonnen inhoud."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import skipUnless
from unittest.mock import patch

from django.test import SimpleTestCase

from audit_checks import open_source_export
from audit_checks.open_source_export import MANIFEST, ExportBlocked, export, main, verify
from audit_checks.publication_guard import LEDGER


@skipUnless(shutil.which("git"), "git ontbreekt (zoals in de runtime-image)")
class OpenSourceExportTests(SimpleTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="open_source_export_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "--quiet")
        for key, value in (
            ("user.name", "Synthetic"),
            ("user.email", "test@example.invalid"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", str(self.repo / "no-hooks")),
        ):
            self.git("config", key, value)
        self.write("app.py", "print('korenschoof')\n")
        self.write("LICENSE", "synthetic license text\n")
        self.write("bin/run.sh", "#!/bin/sh\necho ok\n")
        (self.repo / "bin/run.sh").chmod(0o755)
        self.data: dict[str, Any] = {
            "schema_version": 1,
            "project_license": "AGPL-3.0-or-later",
            "entries": [self.record("app.py"), self.record("LICENSE")],
        }
        self.data["entries"].append(self.record("bin/run.sh", mode="100755"))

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

    def record(self, path: str, review: str = "reviewed", mode: str = "100644") -> dict[str, Any]:
        return {
            "path": path,
            "blob": self.git("hash-object", "--", path).strip(),
            "mode": mode,
            "review": review,
            "decision": "retain",
            "reason": "synthetic test",
            "checks": {"privacy": "synthetic", "rights": "test", "configuration": "no IO"},
        }

    def commit(self) -> str:
        self.write(LEDGER, json.dumps(self.data))
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "synthetic")
        return self.git("rev-parse", "HEAD").strip()

    def files(self, out: Path) -> set[str]:
        return {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()}

    def test_releaseklaar_exporteert_selectie_en_manifest(self) -> None:
        commit = self.commit()
        out = self.root / "uit"
        manifest = export(self.repo, commit, out)
        self.assertEqual(self.files(out), {"app.py", "LICENSE", "bin/run.sh", MANIFEST})
        self.assertFalse((out / ".git").exists())
        self.assertEqual((out / "app.py").read_text(), "print('korenschoof')\n")
        self.assertTrue((out / "bin/run.sh").stat().st_mode & 0o100)
        self.assertFalse((out / "app.py").stat().st_mode & 0o100)
        self.assertEqual(manifest["blokkades"], 0)
        self.assertFalse(manifest["proef"])
        self.assertEqual(json.loads((out / MANIFEST).read_text()), manifest)

    def test_blokkade_schrijft_niets_zonder_proef(self) -> None:
        self.write("pending.py", "x = 1\n")
        self.data["entries"].append(self.record("pending.py", review="pending"))
        commit = self.commit()
        out = self.root / "uit"
        with self.assertRaises(ExportBlocked):
            export(self.repo, commit, out)
        self.assertFalse(out.exists())

    def test_proef_laat_onbeoordeeld_weg(self) -> None:
        self.write("pending.py", "x = 1\n")
        self.data["entries"].append(self.record("pending.py", review="pending"))
        self.write("CLAUDE.md", "intern\n")
        self.data["entries"].append(self.record("CLAUDE.md"))
        commit = self.commit()
        out = self.root / "uit"
        manifest = export(self.repo, commit, out, proef=True)
        self.assertNotIn("pending.py", self.files(out))
        self.assertNotIn("CLAUDE.md", self.files(out))
        self.assertTrue(manifest["proef"])
        self.assertGreater(manifest["blokkades"], 0)

    def test_verouderde_beoordeling_gaat_niet_mee(self) -> None:
        self.write("app.py", "print('gewijzigd na review')\n")
        commit = self.commit()
        manifest = export(self.repo, commit, self.root / "uit", proef=True)
        self.assertNotIn("app.py", {item["path"] for item in manifest["files"]})

    def test_symlink_gaat_nooit_mee(self) -> None:
        (self.repo / "link.py").symlink_to("app.py")
        commit = self.commit()
        out = self.root / "uit"
        with self.assertRaises(ExportBlocked):
            export(self.repo, commit, out)
        export(self.repo, commit, out, proef=True)
        self.assertFalse((out / "link.py").exists())

    def test_doelmap_bestaat_of_ligt_in_repo(self) -> None:
        commit = self.commit()
        bestaand = self.root / "bestaand"
        bestaand.mkdir()
        (bestaand / "eigen.txt").write_text("blijft")
        with self.assertRaisesRegex(ValueError, "bestaat al"):
            export(self.repo, commit, bestaand)
        self.assertEqual((bestaand / "eigen.txt").read_text(), "blijft")
        with self.assertRaisesRegex(ValueError, "binnen de repository"):
            export(self.repo, commit, self.repo / "uit")

    def test_fout_halverwege_laat_geen_halve_map_achter(self) -> None:
        commit = self.commit()
        out = self.root / "uit"
        echt = open_source_export._write
        calls = []

        def faal_bij_tweede(*args: Any) -> None:
            calls.append(args)
            if len(calls) == 2:
                raise OSError("schijf vol")
            echt(*args)

        with (
            patch.object(open_source_export, "_write", faal_bij_tweede),
            self.assertRaises(OSError),
        ):
            export(self.repo, commit, out)
        self.assertFalse(out.exists())

    def test_korte_commit_id_geweigerd(self) -> None:
        commit = self.commit()
        with self.assertRaises(ValueError):
            export(self.repo, commit[:12], self.root / "uit")
        self.assertFalse((self.root / "uit").exists())

    def test_cli_meldt_blokkade_zonder_inhoud(self) -> None:
        self.write("pending.py", "x = 1\n")
        self.data["entries"].append(self.record("pending.py", review="pending"))
        commit = self.commit()
        args = ["--repo", str(self.repo), "--commit", commit, "--out", str(self.root / "uit")]
        fouten, uitvoer = io.StringIO(), io.StringIO()
        with redirect_stderr(fouten), redirect_stdout(uitvoer):
            self.assertEqual(main(args), 1)
            self.assertFalse((self.root / "uit").exists())
            self.assertEqual(main([*args, "--proef"]), 0)
        self.assertIn("niets geschreven", fouten.getvalue())
        self.assertIn("geen publicatietoestemming", uitvoer.getvalue())

    def test_twee_exports_zijn_bytegelijk(self) -> None:
        commit = self.commit()
        een, twee = self.root / "een", self.root / "twee"
        export(self.repo, commit, een)
        export(self.repo, commit, twee)
        self.assertEqual(self.files(een), self.files(twee))
        for path in self.files(een):
            self.assertEqual((een / path).read_bytes(), (twee / path).read_bytes(), path)

    def test_controle_schone_export_ok(self) -> None:
        out = self.root / "uit"
        export(self.repo, self.commit(), out)
        self.assertEqual(verify(out), [])

    def test_controle_vindt_elke_afwijking(self) -> None:
        out = self.root / "uit"
        export(self.repo, self.commit(), out)
        (out / "app.py").write_text("print('ander')\n")
        (out / "LICENSE").unlink()
        (out / "extra.py").write_text("x = 1\n")
        (out / "bin/run.sh").chmod(0o644)
        (out / "link.py").symlink_to("app.py")
        self.assertEqual(
            sorted(verify(out)),
            [
                "extra-bestand: extra.py",
                "geen-gewoon-bestand: link.py",
                "inhoud-gewijzigd: app.py",
                "mode-gewijzigd: bin/run.sh",
                "ontbreekt: LICENSE",
            ],
        )

    def test_controle_cli(self) -> None:
        out = self.root / "uit"
        export(self.repo, self.commit(), out)
        uitvoer = io.StringIO()
        with redirect_stdout(uitvoer):
            self.assertEqual(main(["--controleer", str(out)]), 0)
            (out / "app.py").write_text("print('ander')\n")
            self.assertEqual(main(["--controleer", str(out)]), 1)
        self.assertIn("inhoud-gewijzigd: app.py", uitvoer.getvalue())
