"""Logical JSON state and activation protocol; actual durable browser transactions follow C09."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from tests.offline_proof.publication_fixture import digest


def _record(record: Any) -> None:
    if not isinstance(record, list) or len(record) != 2 or not isinstance(record[0], str):
        raise ValueError("Invalid record")
    key, row = record
    kind, separator, pk = key.partition(":")
    fields = {"value", "parent"} if kind == "child" else {"value"}
    if kind not in ("parent", "child") or not separator or not pk.isdecimal():
        raise ValueError("Invalid object reference")
    if row is not None and (not isinstance(row, dict) or set(row) != fields):
        raise ValueError("Invalid projection fields")
    if row is not None and any(type(value) is not int or value < 0 for value in row.values()):
        raise ValueError("Invalid projection values")


def _manifest(chunk: dict[str, Any], scope: list[Any]) -> None:
    fields = {"scope", "revision", "reset", "index", "total", "digest", "end", "records"}
    if set(chunk) != fields or chunk["scope"] != scope:
        raise ValueError("Invalid scope or missing manifest")
    if any(type(chunk[k]) is not int for k in ("revision", "index", "total")):
        raise ValueError("Invalid numeric manifest")
    if chunk["revision"] < 0 or not 0 <= chunk["index"] < chunk["total"] <= 1000:
        raise ValueError("Invalid group bounds")
    if type(chunk["reset"]) is not bool or type(chunk["end"]) is not bool:
        raise ValueError("Invalid group flags")
    if chunk["end"] != (chunk["index"] == chunk["total"] - 1):
        raise ValueError("Invalid end marker")
    if not isinstance(chunk["records"], list) or not isinstance(chunk["digest"], str):
        raise ValueError("Invalid records or digest")
    for record in chunk["records"]:
        _record(record)


def _complete(stage: dict[str, Any], chunk: dict[str, Any]) -> dict[str, Any]:
    records = [row for i in range(chunk["total"]) for row in stage["parts"][str(i)]]
    base = dict(records)
    if len(base) != len(records) or digest(records) != chunk["digest"]:
        raise ValueError("Incomplete or corrupted group")
    for key, row in base.items():
        if (
            row is not None
            and key.startswith("child:")
            and base.get(f"parent:{row['parent']}") is None
        ):
            raise ValueError("Incomplete relationships")
    return base


class Replica:
    """Serializable logical state; a replacement models, but does not prove, IndexedDB atomicity."""

    def __init__(self, scope: list[Any], state: dict[str, Any] | None = None) -> None:
        self.state = (
            deepcopy(state)
            if state is not None
            else {
                "scope": list(scope),
                "cursor": 0,
                "base": {},
                "pending": {},
                "stage": None,
                "reset_required": False,
            }
        )
        if scope not in ([1, "writer_a"], [2, "writer_b"]) or self.state["scope"] != scope:
            raise ValueError("Workspace actor/tenant changed")

    def reset(self) -> None:
        self.state = {**self.state, "stage": None, "reset_required": True}

    def accept(self, chunk: dict[str, Any], fail: bool = False) -> None:
        _manifest(chunk, self.state["scope"])
        if self.state["reset_required"] and not chunk["reset"]:
            raise ValueError("Snapshot required; retained base and pending work")
        revision, cursor = chunk["revision"], self.state["cursor"]
        if (not chunk["reset"] and revision <= cursor) or (
            revision == cursor and not self.state["reset_required"]
        ):
            return
        if revision < cursor or (not chunk["reset"] and revision != cursor + 1):
            raise ValueError("New snapshot required; retain pending work")
        candidate = deepcopy(self.state)
        stage = self._stage(candidate, chunk)
        candidate["stage"] = stage
        if len(stage["parts"]) == chunk["total"]:
            base = _complete(stage, chunk)
            if fail:
                raise RuntimeError("Interrupted before activation")
            candidate.update(base=base, cursor=revision, stage=None, reset_required=False)
        self.state = candidate

    @staticmethod
    def _stage(candidate: dict[str, Any], chunk: dict[str, Any]) -> dict[str, Any]:
        meta = [chunk[key] for key in ("scope", "revision", "reset", "total", "digest")]
        stage: dict[str, Any] = candidate["stage"] or {"meta": meta, "parts": {}}
        index = str(chunk["index"])
        if stage["meta"] != meta:
            raise ValueError("Conflicting group")
        if index in stage["parts"] and stage["parts"][index] != chunk["records"]:
            raise ValueError("Conflicting duplicate")
        stage["parts"][index] = deepcopy(chunk["records"])
        return stage
