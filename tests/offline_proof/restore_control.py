"""Synthetic single-host restore coordinator, outside the rollbackable SQL database."""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from tests.offline_proof.signed_receipt_fixture import AckIssuer, Connection, apply_signed

FIELDS = {
    "schema",
    "environment_id",
    "generation_uuid",
    "counter",
    "state",
    "restore_id",
    "backup_manifest_sha256",
}


def _uuid(value: Any) -> bool:
    try:
        return type(value) is str and str(UUID(value, version=4)) == value
    except ValueError:
        return False


def _hash(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate control field")
    return result


def _validate(record: Any, environment: str) -> dict[str, Any]:
    if not isinstance(record, dict) or set(record) != FIELDS:
        raise ValueError("Exact control fields required")
    initial = record["restore_id"] is None and record["backup_manifest_sha256"] is None
    if (
        record["schema"] != "restore-control-proof-v1"
        or record["environment_id"] != environment
        or not _uuid(record["generation_uuid"])
        or type(record["counter"]) is not int
        or not 1 <= record["counter"] <= 999999999
        or record["state"] not in ("ready", "restoring")
        or (initial and (record["counter"] != 1 or record["state"] != "ready"))
        or (
            not initial
            and (
                record["counter"] == 1
                or not _uuid(record["restore_id"])
                or not _hash(record["backup_manifest_sha256"])
            )
        )
    ):
        raise ValueError("Invalid control record")
    return record


class RestoreAttempt:
    def __init__(self, record: dict[str, Any]) -> None:
        self.record = deepcopy(record)
        self._manifest = record["backup_manifest_sha256"]
        self._verified = False

    def ready(self, verified_manifest: str) -> None:
        if verified_manifest != self._manifest:
            raise ValueError("Restore manifest differs")
        self._verified = True


class Control:
    def __init__(self, directory: Path, environment: str) -> None:
        info = directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or not re.fullmatch(r"[a-z0-9-]{1,64}", environment)
        ):
            raise ValueError("Private owned control directory and environment required")
        self.directory, self.environment = directory, environment

    @classmethod
    def initialize(cls, directory: Path, environment: str) -> Control:
        control = cls(directory, environment)
        if any(directory.iterdir()):
            raise ValueError("Explicit empty bootstrap required")
        fd = os.open(
            directory / "gate.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            control._publish(
                {
                    "schema": "restore-control-proof-v1",
                    "environment_id": environment,
                    "generation_uuid": str(uuid4()),
                    "counter": 1,
                    "state": "ready",
                    "restore_id": None,
                    "backup_manifest_sha256": None,
                }
            )
        return control

    @classmethod
    def attach(cls, directory: Path, environment: str) -> Control:
        control = cls(directory, environment)
        control.snapshot()
        return control

    @contextmanager
    def _gate(self, exclusive: bool = False) -> Iterator[dict[str, Any]]:
        fd = os.open(self.directory / "gate.lock", os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as lock:
            self._private_file(lock.fileno())
            fcntl.flock(lock, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            fd = os.open(self.directory / "control.json", os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as source:
                self._private_file(source.fileno())
                raw = source.read(4097)
            if len(raw) > 4096:
                raise ValueError("Oversized control record")
            yield _validate(json.loads(raw, object_pairs_hook=_pairs), self.environment)

    @staticmethod
    def _private_file(fd: int) -> None:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Private owned regular control file required")

    def _publish(self, record: dict[str, Any]) -> None:
        raw = json.dumps(_validate(record, self.environment), sort_keys=True).encode("utf-8")
        fd, name = tempfile.mkstemp(prefix=".control-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(raw)
                target.flush()
                os.fsync(target.fileno())
            os.replace(name, self.directory / "control.json")
            directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            Path(name).unlink(missing_ok=True)

    def snapshot(self) -> dict[str, Any]:
        with self._gate() as record:
            return deepcopy(record)

    @contextmanager
    def accept(self, generation_uuid: str, counter: int) -> Iterator[dict[str, Any]]:
        with self._gate() as record:
            if (
                record["state"] != "ready"
                or record["generation_uuid"] != generation_uuid
                or type(counter) is not int
                or record["counter"] != counter
            ):
                raise ValueError("Restore reconciliation required before acceptance")
            yield deepcopy(record)

    @contextmanager
    def restore(self, manifest: str, *, resume_id: str | None = None) -> Iterator[RestoreAttempt]:
        if not _hash(manifest):
            raise ValueError("Backup manifest hash required")
        with self._gate(exclusive=True) as record:
            if resume_id is None:
                if record["state"] != "ready":
                    raise ValueError("Explicit resume required")
                record.update(
                    generation_uuid=str(uuid4()),
                    counter=record["counter"] + 1,
                    state="restoring",
                    restore_id=str(uuid4()),
                    backup_manifest_sha256=manifest,
                )
            elif (
                record["state"] != "restoring"
                or record["restore_id"] != resume_id
                or record["backup_manifest_sha256"] != manifest
            ):
                raise ValueError("Resume attempt differs")
            self._publish(record)  # Also re-sync resumed attempts before their body.
            attempt = RestoreAttempt(record)
            yield attempt
            if not attempt._verified:
                raise ValueError("Restore has not been verified")
            record["state"] = "ready"
            self._publish(record)  # Only after verified body returns normally.


def apply_guarded(
    control: Control,
    generation_uuid: str,
    owner: Connection,
    actor: Connection,
    supplied: dict[str, Any],
    issuer: AckIssuer | None,
    hook: Callable[[str], None] = lambda _: None,
) -> bytes:
    command = deepcopy(supplied)
    with control.accept(generation_uuid, command["generation"]):
        return apply_signed(owner, actor, command, issuer, hook)
