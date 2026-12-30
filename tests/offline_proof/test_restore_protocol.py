"""Native pipe/process negatives with fixed fake tools; not a PostgreSQL restore proof."""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.offline_proof.restore_database_fixture import RestoreWire, encode, run_restore

MODULE = "tests.offline_proof.test_restore_protocol"
ROOT = Path(__file__).resolve().parents[2]
DATABASE = "offline_proof_000000000016"
NONCE = "a" * 32
DUMP = b"PGDMP-fixed-local-protocol-fixture"
GENERATION = "00000000-0000-4000-8000-000000000016"
SCENARIOS = ("ok", "partial", "eof", "version-fail", "dump-fail", "restore-fail", "late-fail")


def note(directory: Path, action: str) -> None:
    with (directory / "calls.jsonl").open("a") as output:
        output.write(json.dumps({"action": action, "pid": os.getpid()}) + "\n")


def proof_worker(scenario: str, directory: Path, args: list[str]) -> int:
    expected = ["run", "--rm", "--no-deps", "-T", "--interactive", "-e"]
    suffix = [
        "proof",
        "python",
        "-m",
        "unittest",
        "tests.offline_proof.test_restore_database",
        "-v",
    ]
    if (
        args[:6] != expected
        or len(args) != 13
        or args[7:] != suffix
        or not re.fullmatch(r"OFFLINE_PROOF_NONCE=[a-f0-9]{32}", args[6])
    ):
        raise ValueError("Unexpected proof argv")
    os.environ["OFFLINE_PROOF_NONCE"] = args[6].split("=", 1)[1]
    note(directory, "proof")
    wire = RestoreWire()
    reply = wire.exchange("backup", {"generation_uuid": GENERATION, "counter": 1})
    note(directory, "backup-reply")
    if scenario == "eof":
        return 0
    wire.exchange("restore", {"manifest_sha256": reply["manifest_sha256"]})
    note(directory, "restore-reply")
    if scenario == "partial":
        sys.stdout.write("unfinished-last-line")
        sys.stdout.flush()
    else:
        print("C16_PROTOCOL_TEST_EVIDENCE complete exchanges", flush=True)
    return 7 if scenario == "late-fail" else 0


def compose_worker(scenario: str, directory: Path, args: list[str]) -> int:
    """Only exact runner argv forms; no caller-selected shell, program, SQL or destination."""
    if scenario not in SCENARIOS:
        raise ValueError("Unknown fixed scenario")
    if args[:1] == ["run"]:
        return proof_worker(scenario, directory, args)
    if (
        len(args) < 8
        or args[:3] != ["exec", "-T", "db"]
        or args[4:7]
        != ["--host=/var/run/postgresql", "--username=postgres", "--dbname=" + DATABASE]
    ):
        raise ValueError("Unexpected tool prefix")
    options = {
        "psql": ["--no-psqlrc", "-Atqc", "SHOW server_version_num"],
        "pg_dump": ["--schema=proof", "--format=custom"],
        "pg_restore": [
            "--clean",
            "--if-exists",
            "--no-owner",
            "--exit-on-error",
            "--single-transaction",
        ],
    }
    tool = args[3]
    if tool not in options or args[7:] != options[tool]:
        raise ValueError("Unexpected tool argv")
    note(directory, tool)
    if tool == "psql":
        if scenario == "version-fail":
            return 7
        print("160015")
    elif tool == "pg_dump":
        sys.stdout.buffer.write(DUMP)
        sys.stdout.buffer.flush()
        if scenario == "dump-fail":
            return 7
    else:
        if sys.stdin.buffer.read(len(DUMP) + 1) != DUMP:
            raise ValueError("Restore stdin differs")
        if scenario == "restore-fail":
            return 7
    return 0


def host_worker(scenario: str, directory: Path) -> int:
    command = [sys.executable, "-B", "-m", MODULE, "compose", scenario, str(directory)]
    try:
        run_restore(command, directory, DATABASE)
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(
            "HOST_RESULT "
            + json.dumps(
                {
                    "error": type(error).__name__,
                    "message": str(error),
                    "returncode": getattr(error, "returncode", None),
                }
            ),
            flush=True,
        )
        return 3
    print("HOST_RESULT " + json.dumps({"error": None}), flush=True)
    return 0


def wire_worker() -> int:
    try:
        RestoreWire().exchange("backup", {"generation_uuid": GENERATION, "counter": 1})
    except ValueError as error:
        print("WIRE_RESULT " + str(error), flush=True)
        return 3
    print("WIRE_RESULT accepted", flush=True)
    return 0


def isolated(
    args: list[str],
    data: bytes = b"",
    timeout: float = 12,
    leader_status: list[int | None] | None = None,
) -> tuple[int, str, str]:
    # Lifecycle: own native process group, bounded communicate; timeout kills only this live group.
    environment = {k: os.environ[k] for k in ("PATH", "TMPDIR") if k in os.environ}
    environment["OFFLINE_PROOF_NONCE"] = NONCE
    process = subprocess.Popen(  # noqa: S603 - fixed local module and fixed worker roles
        [sys.executable, "-B", "-m", MODULE, *args],
        cwd=ROOT,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(data, timeout=timeout)
    except subprocess.TimeoutExpired:
        if leader_status is not None:
            leader_status.append(process.poll())
        # A reaped group leader can still have an owned child holding these pipes open.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate(timeout=5)
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=5)
    assert process.returncode is not None
    return process.returncode, stdout.decode(), stderr.decode()


class RestoreProtocolProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_PROTOCOL") != "1":
            self.skipTest("Explicit standalone protocol runner required; skip is not evidence")

    def test_reply_id_and_framing_on_native_stdin(self) -> None:
        for name, reply_id, newline, expected in [
            ("integer", 1, True, "accepted"),
            ("boolean", True, True, "Reply binding differs"),
            ("float", 1.0, True, "Reply binding differs"),
            ("partial", 1, False, "Missing or oversized reply"),
            ("eof", 1, True, "Missing or oversized reply"),
        ]:
            with self.subTest(case=name):
                manifest = {"schema": "fixed-wire-protocol-fixture"}
                reply = {
                    "id": reply_id,
                    "nonce": NONCE,
                    "action": "backup",
                    "manifest": manifest,
                    "manifest_sha256": hashlib.sha256(encode(manifest)).hexdigest(),
                }
                raw = b"" if name == "eof" else encode(reply) + (b"\n" if newline else b"")
                code, stdout, stderr = isolated(["wire"], raw)
                self.assertEqual(stderr, "")
                self.assertTrue(stdout.startswith("C16B_REQUEST "))
                self.assertIn("WIRE_RESULT " + expected, stdout)
                self.assertEqual(code, 0 if expected == "accepted" else 3)

    def test_host_tool_failure_eof_and_nonzero_after_evidence(self) -> None:
        sequences = {
            "ok": ["proof", "psql", "pg_dump", "backup-reply", "pg_restore", "restore-reply"],
            "partial": ["proof", "psql", "pg_dump", "backup-reply", "pg_restore", "restore-reply"],
            "eof": ["proof", "psql", "pg_dump", "backup-reply"],
            "version-fail": ["proof", "psql"],
            "dump-fail": ["proof", "psql", "pg_dump"],
            "restore-fail": ["proof", "psql", "pg_dump", "backup-reply", "pg_restore"],
            "late-fail": [
                "proof",
                "psql",
                "pg_dump",
                "backup-reply",
                "pg_restore",
                "restore-reply",
            ],
        }
        for scenario in SCENARIOS:
            with (
                self.subTest(case=scenario),
                tempfile.TemporaryDirectory(prefix="offline-c16-protocol-") as temporary,
            ):
                directory = Path(temporary)
                code, stdout, stderr = isolated(["host", scenario, temporary])
                self.assertEqual(stderr, "")
                results = [
                    json.loads(line[len("HOST_RESULT ") :])
                    for line in stdout.splitlines()
                    if line.startswith("HOST_RESULT ")
                ]
                self.assertEqual(len(results), 1)
                expected = (
                    None
                    if scenario == "ok"
                    else (
                        "CalledProcessError"
                        if scenario in ("version-fail", "dump-fail", "restore-fail")
                        else "RuntimeError"
                    )
                )
                self.assertEqual(results[0]["error"], expected)
                self.assertEqual(code, 0 if expected is None else 3)
                if expected == "CalledProcessError":
                    self.assertEqual(results[0]["returncode"], 7)
                if expected == "RuntimeError":
                    self.assertEqual(results[0]["message"], "Incomplete restore proof")
                calls = [
                    json.loads(line)
                    for line in (directory / "calls.jsonl").read_text().splitlines()
                ]
                self.assertEqual([c["action"] for c in calls], sequences[scenario])
                for pid in {c["pid"] for c in calls}:
                    with self.assertRaises(ProcessLookupError):
                        os.kill(pid, 0)
                complete_backup = scenario not in ("version-fail", "dump-fail")
                self.assertEqual((directory / "restore-manifest.json").exists(), complete_backup)
                if complete_backup:
                    manifest = json.loads((directory / "restore-manifest.json").read_text())
                    self.assertEqual(manifest["dump_sha256"], hashlib.sha256(DUMP).hexdigest())
                    self.assertEqual((directory / "restore.dump").read_bytes(), DUMP)
                self.assertEqual(
                    "C16_PROTOCOL_TEST_EVIDENCE" in stdout, scenario in ("ok", "late-fail")
                )

    def test_timeout_reaps_child_after_group_leader_has_exited(self) -> None:
        with tempfile.TemporaryDirectory(prefix="offline-c16-protocol-") as temporary:
            leader_status: list[int | None] = []
            with self.assertRaises(subprocess.TimeoutExpired):
                isolated(["orphan-host", temporary], timeout=0.75, leader_status=leader_status)
            self.assertEqual(leader_status, [0])
            calls = [
                json.loads(line)
                for line in (Path(temporary) / "calls.jsonl").read_text().splitlines()
            ]
            self.assertEqual({c["action"] for c in calls}, {"exited-parent", "pipe-holder"})
            for pid in {c["pid"] for c in calls}:
                deadline = time.monotonic() + 2
                while True:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    self.assertLess(time.monotonic(), deadline, "Owned process still exists")
                    time.sleep(0.01)


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] in ("orphan-host", "pipe-holder"):
        path = Path(sys.argv[2])
        if not path.is_dir() or not path.name.startswith("offline-c16-protocol-"):
            raise ValueError("Own temporary scenario directory required")
        if sys.argv[1] == "orphan-host":
            subprocess.Popen(  # noqa: S603 - fixed own pipe holder
                [sys.executable, "-B", "-m", MODULE, "pipe-holder", str(path)]
            )
            note(path, "exited-parent")
        else:
            note(path, "pipe-holder")
            time.sleep(30)
        return 0
    if len(sys.argv) > 1:
        if sys.argv[1:] == ["wire"]:
            return wire_worker()
        if len(sys.argv) >= 4 and sys.argv[1] in ("compose", "host") and sys.argv[2] in SCENARIOS:
            path = Path(sys.argv[3])
            if not path.is_dir() or not path.name.startswith("offline-c16-protocol-"):
                raise ValueError("Own temporary scenario directory required")
            if sys.argv[1] == "host" and len(sys.argv) == 4:
                return host_worker(sys.argv[2], path)
            if sys.argv[1] == "compose":
                return compose_worker(sys.argv[2], path, sys.argv[4:])
        raise ValueError("Only fixed worker roles accepted")
    os.environ["OFFLINE_PROOF_PROTOCOL"] = "1"
    print("PROTOCOL_RUNTIME " + sys.version, flush=True)
    for path in (Path(__file__), Path(__file__).with_name("restore_database_fixture.py")):
        print(
            "PROTOCOL_SOURCE " + path.name + " " + hashlib.sha256(path.read_bytes()).hexdigest(),
            flush=True,
        )
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(RestoreProtocolProof)
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
