"""Host side of C16d2: a stale pg_restore mid-transaction, then a role fence before resume."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import subprocess
import threading
import time
from typing import IO, Any

from tests.offline_proof.restore_database_fixture import Archive, decode, encode

ACTIONS = ("backup", "restore-start", "fence", "restore")


class CrashArchive(Archive):
    """Fixed four-step protocol; every restore execution uses its own superuser login role."""

    steps = 4

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.roles: list[tuple[str, str]] = []
        self.blocker: subprocess.Popen[bytes] | None = None
        self.stale: subprocess.Popen[bytes] | None = None
        self.feeder: threading.Thread | None = None

    def _exec(self, role: str, password: str, tool: str, application: str) -> list[str]:
        environment = ["-e", "PGPASSWORD=" + password, "-e", "PGAPPNAME=" + application]
        target = ["--host=/var/run/postgresql", "--username=" + role, "--dbname=" + self.database]
        return self.compose + ["exec", "-T", *environment, "db", tool, *target]

    def _sql(self, query: str) -> str:
        # Only fixed statements with generated c16d2_exec_<hex> names and hex passwords.
        return (
            subprocess.check_output(  # noqa: S603 - fixed own PG16 query, generated names only
                self._tool("psql") + ["--no-psqlrc", "-Atqc", query], timeout=15
            )
            .decode("ascii")
            .strip()
        )

    def _role(self) -> tuple[str, str]:
        role, password = "c16d2_exec_" + secrets.token_hex(4), secrets.token_hex(16)
        if not re.fullmatch(r"c16d2_exec_[0-9a-f]{8}", role):
            raise ValueError("Generated role name required")
        self._sql(f"CREATE ROLE {role} LOGIN SUPERUSER PASSWORD '{password}'")
        self.roles.append((role, password))
        return role, password

    def _restore_command(self, role: str, password: str) -> list[str]:
        options = (
            "--clean --if-exists --no-owner --role=postgres --exit-on-error --single-transaction"
        )
        return self._exec(role, password, "pg_restore", "c16d2-restore-" + role) + options.split()

    def _wait(self, query: str, expected: str, label: str) -> None:
        deadline = time.monotonic() + 30
        while self._sql(query) != expected:
            if time.monotonic() >= deadline:
                raise TimeoutError(label)
            time.sleep(0.1)

    def _verified_bytes(self, body: Any) -> bytes:
        if (
            self.manifest is None
            or not isinstance(body, dict)
            or set(body) != {"manifest_sha256"}
            or body["manifest_sha256"] != self._digest()
            or (self.directory / "restore-manifest.json").read_bytes() != encode(self.manifest)
        ):
            raise ValueError("Restore manifest differs")
        raw = self._bytes()
        if hashlib.sha256(raw).hexdigest() != self.manifest["dump_sha256"]:
            raise ValueError("Archive changed")
        return raw

    def _start_stale(self, body: Any) -> None:
        raw = self._verified_bytes(body)
        self.blocker = subprocess.Popen(  # noqa: S603 - own fixed psql session holding one lock
            self._tool("psql") + ["--no-psqlrc", "-Atq", "-v", "ON_ERROR_STOP=1"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        assert self.blocker.stdin is not None and self.blocker.stdout is not None
        self.blocker.stdin.write(
            b"BEGIN; LOCK TABLE proof.parent IN ACCESS SHARE MODE; SELECT 'locked';\n"
        )
        self.blocker.stdin.flush()
        if self.blocker.stdout.readline() != b"locked\n":
            raise RuntimeError("Blocker lock missing")
        role, password = self._role()
        self.stale = subprocess.Popen(  # noqa: S603 - exact verified archive, own PG16 target
            self._restore_command(role, password), stdin=subprocess.PIPE
        )
        assert self.stale.stdin is not None
        # The archive streams from a thread: pg_restore may block on the lock before reading it all.
        self.feeder = threading.Thread(target=self._feed, args=(self.stale.stdin, raw), daemon=True)
        self.feeder.start()
        self._wait(
            f"SELECT count(*) FROM pg_stat_activity WHERE usename='{role}'"  # noqa: S608 - own name
            " AND wait_event_type='Lock' AND backend_xid IS NOT NULL",
            "1",
            "Stale restore not waiting inside its transaction",
        )
        self._report("stale-waiting", role=role)

    def _fence(self) -> None:
        if self.stale is None or self.blocker is None or len(self.roles) != 1:
            raise ValueError("Nothing to fence")
        role, password = self.roles[0]
        self._sql(f"ALTER ROLE {role} NOLOGIN")
        activity = f"FROM pg_stat_activity WHERE usename='{role}'"  # noqa: S608 - own name
        self._sql("SELECT count(pg_terminate_backend(pid)) " + activity)
        self._wait("SELECT count(*) " + activity, "0", "Fence")
        stale_exit = self.stale.wait(timeout=30)
        assert self.feeder is not None
        self.feeder.join(timeout=30)
        if self.feeder.is_alive():
            raise TimeoutError("Archive feeder still blocked")
        assert self.blocker.stdin is not None
        self.blocker.stdin.write(b"ROLLBACK;\n\\q\n")
        self.blocker.stdin.close()
        blocker_exit = self.blocker.wait(timeout=30)
        login = subprocess.run(  # noqa: S603 - fixed probe with the fenced role
            self._exec(role, password, "psql", "c16d2-probe")
            + ["--no-psqlrc", "-Atqc", "SELECT 1"],
            capture_output=True,
            timeout=15,
        )
        denied = b"not permitted to log in" in login.stderr
        if stale_exit == 0 or blocker_exit != 0 or login.returncode == 0 or not denied:
            raise RuntimeError("Fence incomplete")
        self._report(
            "fenced",
            role=role,
            stale_exit=stale_exit,
            login_exit=login.returncode,
            login_denied=denied,
        )

    def _restore_fresh(self, body: Any) -> None:
        raw = self._verified_bytes(body)
        role, password = self._role()
        subprocess.run(  # noqa: S603 - exact verified archive, own PG16 target
            self._restore_command(role, password), input=raw, check=True, timeout=30
        )
        self._sql(f"ALTER ROLE {role} NOLOGIN")
        self._wait(
            "SELECT count(*) FROM pg_stat_activity WHERE usename LIKE 'c16d2_exec_%'", "0", "Idle"
        )
        self._report("restored", role=role)

    def _report(self, phase: str, **values: Any) -> None:
        print("C16D2 HOST " + json.dumps({"phase": phase, **values}, sort_keys=True), flush=True)

    def reply(self, raw: bytes) -> bytes:
        request = decode(raw)
        self.number += 1
        if (
            set(request) != {"id", "nonce", "action", "body"}
            or type(request["id"]) is not int
            or request["id"] != self.number
            or request["nonce"] != self.nonce
            or not 1 <= self.number <= self.steps
            or request["action"] != ACTIONS[self.number - 1]
        ):
            raise ValueError("Unexpected protocol order or run")
        action, body = request["action"], request["body"]
        if action == "backup":
            self._backup(body)
        elif action == "restore-start":
            self._start_stale(body)
        elif action == "fence":
            if body != {}:
                raise ValueError("Empty fence body required")
            self._fence()
        else:
            self._restore_fresh(body)
        return self._answer(action)

    @staticmethod
    def _feed(target: IO[bytes], raw: bytes) -> None:
        try:
            target.write(raw)
            target.close()
        except BrokenPipeError:
            pass  # A fenced stale client may stop reading; its exit code is checked separately.

    def close(self) -> None:
        if self.roles or self.blocker is not None:
            subprocess.run(  # noqa: S603 - fixed cleanup of own generated sessions only
                self._tool("psql")
                + [
                    "--no-psqlrc",
                    "-Atqc",
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
                    " WHERE usename LIKE 'c16d2_exec_%' OR (usename='postgres'"
                    " AND pid<>pg_backend_pid() AND backend_type='client backend')",
                ],
                timeout=15,
                check=False,
            )
        for process in (self.stale, self.blocker):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
