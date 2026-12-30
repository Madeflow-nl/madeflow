"""Native coordinator locks and publication ordering; no database restore claim."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.offline_proof.restore_control import Control

MANIFEST = "a" * 64


class RestoreControlProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        if os.environ.get("OFFLINE_PROOF_CONTROL") != "/proof-control":
            raise RuntimeError("Independent proof control volume required")
        directory = tempfile.TemporaryDirectory(dir="/proof-control")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.control = Control.initialize(self.path, "synthetic-environment")
        self.before = self.control.snapshot()

    def test_explicit_bootstrap_attach_and_no_automatic_repair(self) -> None:
        self.assertEqual(Control.attach(self.path, "synthetic-environment").snapshot(), self.before)
        with self.assertRaises(ValueError):
            Control.initialize(self.path, "synthetic-environment")
        with self.assertRaises(ValueError):
            Control.attach(self.path, "another-environment")
        original = (self.path / "control.json").read_bytes()
        variants = [b"{", original[:-1] + b',"counter":1}', b"x" * 4097]
        for change in (
            {"counter": True},
            {"counter": 0},
            {"extra": 1},
            {"generation_uuid": "invalid"},
            {"state": "restoring"},
            {"counter": float("nan")},
            {"restore_id": self.before["generation_uuid"]},
        ):
            variants.append(json.dumps({**self.before, **change}).encode())
        for raw in variants:
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                (self.path / "control.json").write_bytes(raw)
                Control.attach(self.path, "synthetic-environment")
            self.assertEqual((self.path / "control.json").read_bytes(), raw)
        (self.path / "control.json").unlink()
        with self.assertRaises(FileNotFoundError):
            Control.attach(self.path, "synthetic-environment")
        self.assertEqual([p.name for p in self.path.iterdir()], ["gate.lock"])

    def test_independent_shared_descriptors_and_process_exclusion(self) -> None:
        other = Control.attach(self.path, "synthetic-environment")
        with (
            self.control.accept(self.before["generation_uuid"], 1),
            other.accept(self.before["generation_uuid"], 1),
        ):
            with (self.path / "gate.lock").open("rb") as lock, self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            script = "import fcntl,sys\nf=open(sys.argv[1],'rb')\ntry: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\nexcept BlockingIOError: sys.exit(42)\nsys.exit(0)"
            # Fixed own interpreter/code and private fixture path.
            result = subprocess.run(  # noqa: S603
                [sys.executable, "-c", script, str(self.path / "gate.lock")],
                timeout=5,
                check=False,
            )
            self.assertEqual(result.returncode, 42)
        with (self.path / "gate.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_body_exception_keeps_new_generation_closed_even_after_ready_call(self) -> None:
        inode = (self.path / "gate.lock").stat().st_ino
        for ready in (False, True):
            control = self.control
            if ready:
                prior = control.snapshot()
                resume_id = prior["restore_id"]
            else:
                resume_id = None
            with self.assertRaisesRegex(RuntimeError, "body"):
                with control.restore(MANIFEST, resume_id=resume_id) as attempt:
                    self.assertEqual(attempt.record["state"], "restoring")
                    if ready:
                        attempt.ready(MANIFEST)
                    raise RuntimeError("body")
            current = Control.attach(self.path, "synthetic-environment").snapshot()
            self.assertEqual((current["counter"], current["state"]), (2, "restoring"))
            self.assertNotEqual(current["generation_uuid"], self.before["generation_uuid"])
            with self.assertRaises(ValueError), control.accept(current["generation_uuid"], 2):
                self.fail("Restoring must block acceptance")
        self.assertEqual((self.path / "gate.lock").stat().st_ino, inode)

    def test_resume_requires_same_attempt_and_manifest_without_increment(self) -> None:
        with self.assertRaises(ValueError), self.control.restore(MANIFEST):
            pass  # No verification cannot publish ready.
        pending = self.control.snapshot()
        for manifest, resume_id in (
            (MANIFEST, None),
            (MANIFEST, "wrong"),
            ("b" * 64, pending["restore_id"]),
        ):
            with self.subTest(resume_id=resume_id), self.assertRaises(ValueError):
                with self.control.restore(manifest, resume_id=resume_id):
                    self.fail("Wrong resume entered body")
            self.assertEqual(self.control.snapshot(), pending)
        with self.assertRaises(ValueError):
            with self.control.restore(MANIFEST, resume_id=pending["restore_id"]) as attempt:
                attempt.ready("b" * 64)
        with self.control.restore(MANIFEST, resume_id=pending["restore_id"]) as attempt:
            attempt.record["counter"] = 99  # Public copy cannot alter coordinator authority.
            attempt.ready(MANIFEST)
        self.assertEqual(self.control.snapshot(), {**pending, "state": "ready"})
        for generation, counter in (
            (self.before["generation_uuid"], 1),
            (pending["generation_uuid"], 1),
            (pending["generation_uuid"], True),
        ):
            with self.assertRaises(ValueError), self.control.accept(generation, counter):
                self.fail("Mismatched generation passed")
        with self.control.accept(pending["generation_uuid"], 2):
            pass

    def test_resume_resyncs_generation_after_failed_begin_directory_sync(self) -> None:
        real_sync = os.fsync
        calls = []

        def fail_directory(fd: int) -> None:
            calls.append(fd)
            if len(calls) % 2 == 0:
                raise OSError("directory sync")
            real_sync(fd)

        for resume in (False, True):
            attempt_id = self.control.snapshot()["restore_id"] if resume else None
            with patch("tests.offline_proof.restore_control.os.fsync", side_effect=fail_directory):
                with self.assertRaises(OSError):
                    with self.control.restore(MANIFEST, resume_id=attempt_id):
                        self.fail("Unsynced generation must not enter restore body")
            current = self.control.snapshot()
            self.assertEqual((current["counter"], current["state"]), (2, "restoring"))
        with self.control.restore(MANIFEST, resume_id=current["restore_id"]) as attempt:
            attempt.ready(MANIFEST)
        self.assertEqual(self.control.snapshot(), {**current, "state": "ready"})

    def test_publication_failure_never_enters_body_and_ready_sync_failure_is_explicit(self) -> None:
        module = "tests.offline_proof.restore_control.os."
        for method in ("replace", "fsync"):
            with (
                patch(module + method, side_effect=OSError("publication")),
                self.assertRaises(OSError),
            ):
                with self.control.restore(MANIFEST):
                    self.fail("Unsynced beginning entered body")
            self.assertEqual(self.control.snapshot(), self.before)
        real_sync, calls = os.fsync, []

        def fail_ready_directory(fd: int) -> None:
            calls.append(fd)
            if len(calls) == 4:
                raise OSError("ready directory sync")
            real_sync(fd)

        with patch(module + "fsync", side_effect=fail_ready_directory), self.assertRaises(OSError):
            with self.control.restore(MANIFEST) as attempt:
                attempt.ready(MANIFEST)  # Verified body; only final directory sync fails.
        current = self.control.snapshot()
        self.assertEqual((len(calls), current["counter"], current["state"]), (4, 2, "ready"))
        with self.assertRaises(ValueError), self.control.accept(self.before["generation_uuid"], 1):
            self.fail("Old generation passed after publication error")
        self.assertEqual(sorted(p.name for p in self.path.iterdir()), ["control.json", "gate.lock"])
        print("C16A CONTROL native shared/exclusive, resume, publication boundaries", flush=True)
