"""Hooks controleren ook een gecommitte wijziging in een schone CI-checkout."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.test import SimpleTestCase

from audit_checks.git_diff import get_diff
from audit_checks.service_test_coverage import find_violations


@skipUnless(
    shutil.which("git"),
    "git ontbreekt (zoals in de runtime-image); deze tests draaien op de ontwikkelmachine",
)
class HookDiffContextTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self._git("init", "-q")
        self._git("config", "user.name", "Local Test")
        self._git("config", "user.email", "test@example.invalid")
        self._git("config", "core.hooksPath", "/dev/null")
        (self.root / "sample").mkdir()
        (self.root / "sample/services.py").write_text("def legacy():\n    pass\n")
        self._git("add", "sample/services.py")
        self._git("commit", "-qm", "baseline")
        self.before = self._git("rev-parse", "HEAD").strip()
        self.env = patch.dict(os.environ, {"PRE_COMMIT_FROM_REF": "", "PRE_COMMIT_TO_REF": ""})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _git(self, *args: str) -> str:
        return subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,  # noqa: S607
        ).stdout

    def test_get_diff_bewaakt_staged_en_schone_gecommitte_checkout(self) -> None:
        path = self.root / "sample/services.py"
        path.write_text(path.read_text() + "\ndef added_without_test():\n    pass\n")
        self._git("add", "sample/services.py")
        staged = get_diff("-U0", cwd=self.root)
        self.assertEqual(len(find_violations(staged, self.root)), 1)
        self._git("commit", "-qm", "change")
        self.assertEqual(get_diff("-U0", cwd=self.root), "")
        with patch.dict(
            os.environ, {"PRE_COMMIT_FROM_REF": self.before, "PRE_COMMIT_TO_REF": "HEAD"}
        ):
            reviewed = get_diff("-U0", cwd=self.root)
        self.assertEqual(staged, reviewed)
        self.assertEqual(len(find_violations(reviewed, self.root)), 1)
        self.assertNotIn("+def legacy", reviewed)

    def test_get_diff_met_gedeeltelijk_of_ongeldig_bereik_faalt(self) -> None:
        with (
            patch.dict(os.environ, {"PRE_COMMIT_FROM_REF": self.before}),
            self.assertRaises(ValueError),
        ):
            get_diff(cwd=self.root)
        with (
            patch.dict(
                os.environ, {"PRE_COMMIT_FROM_REF": "does-not-exist", "PRE_COMMIT_TO_REF": "HEAD"}
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            get_diff(cwd=self.root)
        with (
            patch.dict(os.environ, {"PRE_COMMIT_FROM_REF": "--help", "PRE_COMMIT_TO_REF": "HEAD"}),
            self.assertRaises(ValueError),
        ):
            get_diff(cwd=self.root)

    def test_nieuwe_service_met_test_blijft_toegestaan(self) -> None:
        (self.root / "sample/services.py").write_text("def added():\n    pass\n")
        (self.root / "sample/tests_services.py").write_text("def test_added():\n    added()\n")
        self._git("add", "sample/services.py", "sample/tests_services.py")
        self.assertEqual(find_violations(get_diff("-U0", cwd=self.root), self.root), [])

    def test_raw_input_hook_ziet_nieuwe_code_in_committed_ci_diff(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        (self.root / ".venv").symlink_to(
            Path(sys.executable).parent.parent, target_is_directory=True
        )
        (self.root / "audit_checks").mkdir()
        for name in ("__init__.py", "base.py", "git_diff.py"):
            shutil.copyfile(repo / "audit_checks" / name, self.root / "audit_checks" / name)
        path = self.root / "sample/views.py"
        # Bouw de onveilige fixture zonder dat deze test zelf op een view lijkt.
        path.write_text("def bad(request):\n    return request." 'POST.get("name")\n')
        self._git("add", "sample/views.py")
        self._git("commit", "-qm", "unsafe view")
        env = dict(os.environ, PRE_COMMIT_FROM_REF=self.before, PRE_COMMIT_TO_REF="HEAD")
        result = subprocess.run(  # noqa: S603
            ["bash", str(repo / "scripts/check_no_raw_post_get.sh")],  # noqa: S607
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("BLOCKED: raw", result.stdout, result.stderr)
