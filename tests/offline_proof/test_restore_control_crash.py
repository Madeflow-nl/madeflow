"""Native process crashes around real control-file publication, without SQL or powerloss."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from tests.offline_proof.restore_control import Control

MODULE = "tests.offline_proof.test_restore_control_crash"
ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENT = "synthetic-control-crash"
MANIFEST = "a" * 64
PHASES = tuple(
    f"{publication}-{point}"
    for publication in (1, 2)
    for point in ("file-synced", "before-replace", "after-replace", "directory-synced")
) + ("body-enter", "body-verified")


def crash_worker(directory: Path, phase: str) -> None:
    """Wrap real syscalls only to stop our own process at an observed boundary."""
    if phase not in PHASES:
        raise ValueError("Unknown fixed crash phase")
    control = Control.attach(directory, ENVIRONMENT)
    publication, entered, verified = 0, False, False
    original_attempt: dict[str, Any] | None = None
    real_replace, real_fsync = os.replace, os.fsync

    def stop(point: str) -> None:
        if point != phase:
            return
        print(
            json.dumps(
                {
                    "phase": point,
                    "pid": os.getpid(),
                    "entered": entered,
                    "verified": verified,
                    "attempt": original_attempt,
                }
            ),
            flush=True,
        )
        os.kill(os.getpid(), signal.SIGSTOP)
        raise RuntimeError("Stopped worker must never resume")

    def replace(source: Any, target: Any) -> None:
        nonlocal publication
        if Path(target) != directory / "control.json":
            raise ValueError("Unexpected replacement target")
        publication += 1
        stop(f"{publication}-before-replace")
        real_replace(source, target)
        stop(f"{publication}-after-replace")

    def fsync(fd: int) -> None:
        real_fsync(fd)
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            stop(f"{publication}-directory-synced")
        else:
            stop(f"{publication + 1}-file-synced")

    with patch("os.replace", replace), patch("os.fsync", fsync):
        with control.restore(MANIFEST) as attempt:
            original_attempt = dict(attempt.record)
            entered = True
            stop("body-enter")
            attempt.ready(MANIFEST)
            verified = True
            stop("body-verified")
    raise RuntimeError("Requested crash phase was not reached")


def kill_at(directory: Path, phase: str) -> dict[str, Any]:
    """Observe a real stopped child before killing and reaping that exact process."""
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-B", "-m", MODULE, "--worker", str(directory), phase],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        assert process.stdout is not None
        if not select.select([process.stdout], [], [], 10)[0]:
            raise TimeoutError("Crash worker did not report its boundary")
        line = process.stdout.readline(4097)
        if not line.endswith(b"\n") or len(line) > 4096:
            raise ValueError("Incomplete crash marker")
        marker: dict[str, Any] = json.loads(line)
        if marker["pid"] != process.pid or marker["phase"] != phase:
            raise ValueError("Crash marker identity differs")
        deadline = time.monotonic() + 5
        while True:
            pid, status = os.waitpid(process.pid, os.WNOHANG | os.WUNTRACED)
            if pid:
                if not os.WIFSTOPPED(status) or os.WSTOPSIG(status) != signal.SIGSTOP:
                    raise RuntimeError("Worker exited instead of stopping")
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Worker marker was not followed by SIGSTOP")
            time.sleep(0.01)
        with (directory / "gate.lock").open("rb") as independent:
            try:
                fcntl.flock(independent.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                marker["exclusive_lock_observed"] = True
            else:
                raise RuntimeError("Stopped restore did not hold the exclusive gate")
        os.kill(process.pid, signal.SIGKILL)
        output, error = process.communicate(timeout=5)
        if process.returncode != -signal.SIGKILL or output or error:
            raise RuntimeError("Unexpected crash exit or output")
        marker.update(stopped=True, returncode=process.returncode)
        return marker
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate(timeout=5)


class ControlCrashProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_CONTROL_CRASH_REQUIRED") != "1":
            self.skipTest("Explicit native crash runner required; skip is not evidence")

    def exercise(self, phase: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="offline-control-crash-") as temporary:
            directory = Path(temporary)
            control = Control.initialize(directory, ENVIRONMENT)
            before = control.snapshot()
            lock_inode = (directory / "gate.lock").stat().st_ino
            marker = kill_at(directory, phase)
            with self.assertRaises(ProcessLookupError):
                os.kill(marker["pid"], 0)
            self.assertEqual((directory / "gate.lock").stat().st_ino, lock_inode)
            reopened = Control.attach(directory, ENVIRONMENT)
            current = reopened.snapshot()
            unstarted = phase in ("1-file-synced", "1-before-replace")
            complete = phase in ("2-after-replace", "2-directory-synced")
            self.assertEqual(marker["entered"], phase.startswith("2-") or phase.startswith("body"))
            self.assertEqual(marker["verified"], phase.startswith("2-") or phase == "body-verified")
            if marker["entered"]:
                self.assertEqual(current, {**marker["attempt"], "state": current["state"]})
            else:
                self.assertIsNone(marker["attempt"])
            if unstarted:
                self.assertEqual(current, before)
                with reopened.accept(before["generation_uuid"], 1):
                    pass
                with reopened.restore(MANIFEST) as attempt:
                    self.assertEqual(attempt.record["counter"], 2)
                    attempt.ready(MANIFEST)
                expected = {**attempt.record, "state": "ready"}
            else:
                self.assertEqual(current["counter"], 2)
                self.assertNotEqual(current["generation_uuid"], before["generation_uuid"])
                self.assertEqual(current["backup_manifest_sha256"], MANIFEST)
                self.assertEqual(current["state"], "ready" if complete else "restoring")
                with self.assertRaises(ValueError):
                    with reopened.accept(before["generation_uuid"], 1):
                        self.fail("Old generation accepted")
                if complete:
                    expected = current
                    with self.assertRaises(ValueError):
                        with reopened.restore(MANIFEST, resume_id=current["restore_id"]):
                            self.fail("Completed restore resumed")
                else:
                    expected = self.resume(reopened, current)
            self.assertEqual(reopened.snapshot(), expected)
            with reopened.accept(expected["generation_uuid"], expected["counter"]) as accepted:
                self.assertEqual(accepted, expected)
            return {**marker, "after_crash": current, "after_recovery": expected}

    def resume(self, control: Control, current: dict[str, Any]) -> dict[str, Any]:
        with self.assertRaises(ValueError):
            with control.accept(current["generation_uuid"], current["counter"]):
                self.fail("Restoring generation accepted")
        for manifest, resume_id in (
            (MANIFEST, None),
            ("b" * 64, current["restore_id"]),
            (MANIFEST, "00000000-0000-4000-8000-000000000016"),
        ):
            with self.assertRaises(ValueError):
                with control.restore(manifest, resume_id=resume_id):
                    self.fail("Wrong recovery accepted")
            self.assertEqual(control.snapshot(), current)
        with control.restore(MANIFEST, resume_id=current["restore_id"]) as attempt:
            self.assertEqual(attempt.record, current)
            attempt.ready(MANIFEST)
        return {**current, "state": "ready"}

    def test_actual_kill_at_ten_publication_boundaries(self) -> None:
        reports = []
        for phase in PHASES:
            with self.subTest(phase=phase):
                reports.append(self.exercise(phase))
        self.assertEqual(len(reports), 10)
        print(
            "CONTROL CRASH EVIDENCE "
            + json.dumps(
                {
                    "cases": reports,
                    "sql_restore": False,
                    "powerloss": False,
                    "sources": {
                        name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                        for name in (
                            "tests/offline_proof/restore_control.py",
                            "tests/offline_proof/test_restore_control_crash.py",
                        )
                    },
                },
                sort_keys=True,
            ),
            flush=True,
        )


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        crash_worker(Path(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) == 1:
        os.environ["OFFLINE_CONTROL_CRASH_REQUIRED"] = "1"
        unittest.main(verbosity=2)
    else:
        raise SystemExit("Only fixed native crash invocation supported")
