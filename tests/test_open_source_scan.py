"""Open-source-scan met verzonnen zoektermen en een synthetische Git-repo."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import skipUnless

from django.test import SimpleTestCase

from audit_checks.open_source_scan import candidates, main, scan, scan_kind, write_ledger
from audit_checks.publication_guard import LEDGER

TERMS = ["korenschoof", "bakker jansen"]


class ScanTests(SimpleTestCase):
    def test_schoon_bestand(self) -> None:
        self.assertEqual(scan(b"def f():\n    return 1\n", TERMS), [])

    def test_zoekterm_hoofdletterongevoelig_en_als_woord(self) -> None:
        self.assertEqual(scan(b"# De KorenSchoof bakt", TERMS), ["zoekterm"])
        self.assertEqual(scan(b"korenschoofje = 1", TERMS), [])
        self.assertEqual(scan(b"bij Bakker\n  Jansen", TERMS), ["zoekterm"])

    def test_email_alleen_voorbeelddomeinen_veilig(self) -> None:
        for veilig in ("a@example.com", "x@shop.example", "y@b.nl", "z@demo.test"):
            self.assertEqual(scan(veilig.encode(), TERMS), [], veilig)
        self.assertEqual(scan(b"info@bakkerijdevries.nl", TERMS), ["email"])

    def test_telefoon_iban_sleutel_ip_licentie(self) -> None:
        self.assertEqual(scan(b"bel 06-29837451", TERMS), ["telefoon"])
        self.assertEqual(scan(b"tel 06-12345678", TERMS), [])
        self.assertEqual(scan(b"NL65RABO1357924680", TERMS), ["iban"])
        self.assertEqual(scan(b"NL91ABNA0417164300", TERMS), [])
        self.assertEqual(scan(b"key = 'live_" + b"a" * 30 + b"'", TERMS), ["sleutel"])
        self.assertEqual(scan(b"host 88.12.4.9", TERMS), ["ip"])
        self.assertEqual(scan(b"host 127.0.0.1 en 192.0.2.4", TERMS), [])
        self.assertEqual(scan(b"/* @license MIT */", TERMS), ["licentiekop"])

    def test_v2_voorbeeldwaarden_zijn_veilig(self) -> None:
        for veilig in (
            b"a@test.nl",
            b"x@mail.bakkerij.nl",
            b"ops@madeflow.nl",
            b"bel 0611111111",
            b"bel 010-0000000",
            b"ip 172.18.0.6 en 10.0.0.1 en 8.8.8.8 en 93.184.216.34",
            b"ip 169.254.169.254 en 224.0.0.1",
            b"NL00INGB0009876543",
            b'<path d="M1.758-.867.273.999.471.148.67"/>',
            b'<path d="c-3.074.149.198"/>',
        ):
            self.assertEqual(scan(veilig, TERMS), [], veilig)

    def test_v2_echte_vormen_blijven_treffers(self) -> None:
        self.assertEqual(scan(b"jan@bakkerijdevries.nl", TERMS), ["email"])
        self.assertEqual(scan(b"bel 0612983745", TERMS), ["telefoon"])
        self.assertEqual(scan(b"client 83.10.20.30", TERMS), ["ip"])
        self.assertEqual(scan(b"NL09SNSB2468013579", TERMS), ["iban"])

    def test_migratie_met_dataoperatie_blijft_handwerk(self) -> None:
        schema = b"operations = [migrations.AddField(model_name='x', name='y')]\n"
        data = b"operations = [migrations.RunPython(vul, migrations.RunPython.noop)]\n"
        sql = b"operations = [migrations.RunSQL('UPDATE x SET y = 1')]\n"
        self.assertEqual(scan_kind(schema, TERMS, "data-migrations"), [])
        self.assertEqual(scan_kind(data, TERMS, "data-migrations"), ["datamigratie"])
        self.assertEqual(scan_kind(sql, TERMS, "data-migrations"), ["datamigratie"])
        self.assertEqual(scan_kind(data, TERMS, "source"), [])

    def test_binair_nooit_schoon(self) -> None:
        self.assertEqual(scan(b"\xff\xfe\x00", TERMS), ["binair"])


class CandidateTests(SimpleTestCase):
    def test_alleen_eigen_bron_zonder_besluit(self) -> None:
        files = {
            "app/views.py": ("100644", "a" * 40),
            "app/migrations/0001_x.py": ("100644", "b" * 40),
            "app/static/vendor/lib.js": ("100644", "c" * 40),
            "app/aanpassen.py": ("100644", "d" * 40),
            "app/klaar.py": ("100644", "e" * 40),
            "CLAUDE.md": ("100644", "f" * 40),
            "ander/views.py": ("100644", "0" * 40),
        }
        records: dict[str, dict[str, Any]] = {
            "app/aanpassen.py": {"decision": "adapt", "review": "pending"},
            "app/klaar.py": {"decision": "retain", "review": "reviewed"},
        }
        self.assertEqual(candidates(records, files, ["app"]), ["app/views.py"])

    def test_soort_documentatie_apart_te_kiezen(self) -> None:
        files = {
            "app/views.py": ("100644", "a" * 40),
            "docs/uitleg.md": ("100644", "b" * 40),
            "app/README.md": ("100644", "c" * 40),
        }
        docs = frozenset({"documentation"})
        self.assertEqual(
            candidates({}, files, ["app", "docs"], docs), ["app/README.md", "docs/uitleg.md"]
        )
        self.assertEqual(candidates({}, files, ["app", "docs"]), ["app/views.py"])


class LedgerTests(SimpleTestCase):
    def test_rondgang_en_invoegen_gesorteerd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "selection.json"
            entry = {"path": "b.py", "blob": "1" * 40, "checks": {"privacy": "é"}}
            data = {"schema_version": 1, "project_license": "X", "entries": [entry]}
            ledger.write_text(
                '{\n  "schema_version": 1,\n  "project_license": "X",\n  "entries": [\n    '
                + json.dumps(entry, ensure_ascii=False)
                + "\n  ]\n}\n",
                encoding="utf-8",
            )
            before = ledger.read_bytes()
            write_ledger(ledger, [])
            self.assertEqual(ledger.read_bytes(), before)
            write_ledger(ledger, [{**entry, "path": "a.py"}])
            paths = [e["path"] for e in json.loads(ledger.read_bytes())["entries"]]
            self.assertEqual(paths, ["a.py", "b.py"])
            self.assertEqual(
                json.loads(ledger.read_bytes())["project_license"], data["project_license"]
            )


@skipUnless(shutil.which("git"), "git ontbreekt (zoals in de runtime-image)")
class MainTests(SimpleTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="open_source_scan_")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Synthetic")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "core.hooksPath", str(self.repo / "no-hooks"))
        (self.repo / "app").mkdir()
        (self.repo / "app/schoon.py").write_text("x = 1\n")
        (self.repo / "app/vies.py").write_text("# bakker jansen\n")
        (self.repo / LEDGER).parent.mkdir(parents=True)
        (self.repo / LEDGER).write_text(
            '{\n  "schema_version": 1,\n  "project_license": "AGPL-3.0-or-later",\n'
            '  "entries": [\n  ]\n}\n'
        )
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "synthetic")
        self.terms = self.repo / "termen.txt"
        self.terms.write_text("# privé\nbakker jansen\n")

    def git(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603 - synthetische lokale repository
            ["git", "-C", str(self.repo), *args],  # noqa: S607 - lokale git
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def test_schrijft_alleen_schone_bestanden_zonder_waarde_te_tonen(self) -> None:
        commit = self.git("rev-parse", "HEAD").strip()
        uit = io.StringIO()
        args = ["--repo", str(self.repo), "--commit", commit, "--zoektermen", str(self.terms)]
        with redirect_stdout(uit):
            self.assertEqual(main([*args, "--schrijf", "app"]), 0)
        self.assertIn("treffer: app/vies.py: zoekterm", uit.getvalue())
        self.assertNotIn("jansen", uit.getvalue())
        entries = json.loads((self.repo / LEDGER).read_bytes())["entries"]
        self.assertEqual([e["path"] for e in entries], ["app/schoon.py"])
        self.assertEqual(entries[0]["review"], "reviewed")
        self.assertEqual(entries[0]["blob"], self.git("rev-parse", "HEAD:app/schoon.py").strip())
        self.assertTrue(all(entries[0]["checks"].values()))
        self.assertIn("broncode", entries[0]["reason"])

    def test_documentatie_krijgt_eigen_reden(self) -> None:
        (self.repo / "app/uitleg.md").write_text("Uitleg\n")
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "doc")
        commit = self.git("rev-parse", "HEAD").strip()
        args = ["--repo", str(self.repo), "--commit", commit, "--zoektermen", str(self.terms)]
        with redirect_stdout(io.StringIO()):
            main([*args, "--soort", "documentation", "--schrijf", "app"])
        entries = json.loads((self.repo / LEDGER).read_bytes())["entries"]
        self.assertEqual([e["path"] for e in entries], ["app/uitleg.md"])
        self.assertIn("documentatie", entries[0]["reason"])

    def test_schemamigratie_krijgt_eigen_reden(self) -> None:
        (self.repo / "app/migrations").mkdir()
        (self.repo / "app/migrations/0001_initial.py").write_text("ops = ['AddField']\n")
        (self.repo / "app/migrations/0002_vul.py").write_text("ops = ['RunPython']\n")
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "migraties")
        commit = self.git("rev-parse", "HEAD").strip()
        args = ["--repo", str(self.repo), "--commit", commit, "--zoektermen", str(self.terms)]
        uit = io.StringIO()
        with redirect_stdout(uit):
            main([*args, "--soort", "data-migrations", "--schrijf", "app"])
        self.assertIn("treffer: app/migrations/0002_vul.py: datamigratie", uit.getvalue())
        entries = json.loads((self.repo / LEDGER).read_bytes())["entries"]
        self.assertEqual([e["path"] for e in entries], ["app/migrations/0001_initial.py"])
        self.assertIn("alleen schema", entries[0]["reason"])
