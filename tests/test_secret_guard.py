"""Regressietests voor de repositorybrede secretguard."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent
ALLOW_MARKER = "secretguard: allow-synthetic"


def _mailgun_key(char: str = "a") -> str:
    return "key-" + (char * 32)


class SecretGuardTests(SimpleTestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="secret_guard_")
        self.tmp = Path(self.temp_dir.name)
        self.addCleanup(self.temp_dir.cleanup)

    def _write(self, name: str, content: str) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _run(self, *files: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - sys.executable en vaste module
            [sys.executable, "-m", "audit_checks.secret_guard", *(str(path) for path in files)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_staged_mode_scant_alleen_aangeleverde_bestanden(self) -> None:
        clean = self._write("clean.py", "DEBUG = False\n")
        unstaged = self._write("unstaged.py", f'TOKEN = "{_mailgun_key()}"\n')

        result = self._run(clean)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(str(unstaged), result.stdout + result.stderr)

    def test_all_files_mode_vindt_secret_buiten_secrets_map(self) -> None:
        clean = self._write("clean.py", "DEBUG = False\n")
        leaked = self._write("docs/report.txt", f"Mailgun API key: {_mailgun_key('b')}\n")

        result = self._run(clean, leaked)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[mailgun-key]", result.stdout)
        self.assertIn("report.txt:1", result.stdout)
        self.assertNotIn(_mailgun_key("b"), result.stdout + result.stderr)

    def test_mailgun_html_context_vindt_waarde_zonder_prefix(self) -> None:
        value = "c" * 32
        leaked = self._write(
            "audit.html",
            f"<td>Mailgun API credential</td><td>{value}</td>\n",
        )

        result = self._run(leaked)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[mailgun-api-context]", result.stdout)
        self.assertNotIn(value, result.stdout + result.stderr)

    def test_private_key_header_wordt_gevonden(self) -> None:
        header = "-----BEGIN " + "PRIVATE KEY-----"
        leaked = self._write("private.pem", header + "\nsynthetic\n")

        result = self._run(leaked)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[private-key]", result.stdout)
        self.assertNotIn(header, result.stdout + result.stderr)

    def test_bekende_providerprefixen_worden_gevonden(self) -> None:
        samples = (
            ("aws-access-key", "AKIA" + ("A" * 16)),
            ("github-token", "ghp_" + ("a" * 36)),
            ("stripe-live-key", "sk_" + "live_" + ("a" * 24)),
        )
        for kind, value in samples:
            with self.subTest(kind=kind):
                leaked = self._write(f"{kind}.txt", f"credential={value}\n")
                result = self._run(leaked)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"[{kind}]", result.stdout)
                self.assertNotIn(value, result.stdout + result.stderr)

    def test_allow_marker_laat_alleen_dezelfde_synthetische_regel_toe(self) -> None:
        allowed = self._write(
            "fixture.txt",
            f"MAILGUN_API_KEY={_mailgun_key('d')}  # {ALLOW_MARKER}\n",
        )

        result = self._run(allowed)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_allow_marker_staat_geen_secret_op_andere_regel_toe(self) -> None:
        leaked = self._write(
            "fixture.txt",
            f"# {ALLOW_MARKER}\nMAILGUN_API_KEY={_mailgun_key('f')}\n",
        )

        result = self._run(leaked)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[mailgun-key]", result.stdout)

    def test_binaire_invoer_wordt_veilig_overgeslagen(self) -> None:
        binary = self.tmp / "fixture.bin"
        binary.write_bytes(b"\x00" + _mailgun_key("e").encode("ascii"))

        result = self._run(binary)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_scannerfout_faalt_dicht_zonder_exceptiondetails(self) -> None:
        missing = self.tmp / "missing.txt"

        result = self._run(missing)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[scanner-error]", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_secrets_map_blokkeert_plat_bestand(self) -> None:
        plaintext = self._write("secrets/local.env", "PASSWORD=synthetic-value\n")

        result = self._run(plaintext)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[plaintext-secret-file]", result.stdout)

    def test_geneste_readme_in_secrets_map_is_geen_allowlist(self) -> None:
        nested = self._write("secrets/nested/README.md", "synthetic\n")

        result = self._run(nested)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[plaintext-secret-file]", result.stdout)

    def test_onversleutelde_sops_waarde_faalt(self) -> None:
        plaintext = self._write("secrets/feature.env.sops", "PASSWORD=synthetic-value\n")

        result = self._run(plaintext)

        self.assertEqual(result.returncode, 1)
        self.assertIn("[unencrypted-sops-value]", result.stdout)

    def test_versleuteld_sops_bestand_blijft_toegestaan(self) -> None:
        encrypted = self._write(
            "secrets/feature.env.sops",
            "SECRET_KEY=ENC[AES256_GCM,data:synthetic,tag:synthetic,type:str]\n",
        )

        result = self._run(encrypted)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_precommit_geeft_textbestanden_aan_de_scanner_door(self) -> None:
        config_path = REPO_ROOT / ".pre-commit-config.yaml"
        if not config_path.is_file():
            self.skipTest("pre-commitconfig ontbreekt bewust in runtime-image")
        config = config_path.read_text(encoding="utf-8")
        hook = config.split("- id: no-plaintext-secrets", 1)[1].split("- id:", 1)[0]

        self.assertIn("types: [text]", hook)
        self.assertNotIn("pass_filenames: false", hook)
