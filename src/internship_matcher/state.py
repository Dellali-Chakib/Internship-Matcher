"""Immutable snapshots plus an atomic pointer; no GitHub durability implied."""

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import ContextManager, Protocol

from .errors import InvalidData, StateError
from .schemas import MAX_DATASET_BYTES, VALIDATOR_VERSION, decode_json
from .upstream import BRANCH, LISTINGS_PATH, REPOSITORY, git_blob_sha, valid_sha


@dataclass(frozen=True)
class SnapshotState:
    schema_version: int
    validator_version: int
    repository: str
    branch: str
    source_path: str
    validated_commit_sha: str
    blob_sha: str
    last_successful_check_at: str
    snapshot_path: str
    record_count: int


class StateStore(Protocol):
    """Future durable runners must restore/store the entire state directory."""
    def lock(self) -> ContextManager: ...
    def load(self) -> SnapshotState | None: ...
    def save(self, state: SnapshotState, data: bytes | None = None) -> None: ...


class FileStateStore:
    def __init__(self, directory: Path):
        self.directory = directory

    @contextmanager
    def lock(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / ".lock").open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StateError("state_busy") from None
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def load(self) -> SnapshotState | None:
        path = self.directory / "state.json"
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            if len(raw) > 16_384:
                raise ValueError
            state = SnapshotState(**decode_json(raw))
            stamp = datetime.fromisoformat(state.last_successful_check_at)
            if (type(state.schema_version) is not int or state.schema_version != 1
                    or type(state.validator_version) is not int or state.validator_version != VALIDATOR_VERSION
                    or (state.repository, state.branch, state.source_path) != (REPOSITORY, BRANCH, LISTINGS_PATH)
                    or not valid_sha(state.validated_commit_sha) or not valid_sha(state.blob_sha)
                    or state.snapshot_path != f"snapshots/{state.blob_sha}.json"
                    or type(state.record_count) is not int or not 0 < state.record_count <= 100_000
                    or stamp.tzinfo is None or stamp.utcoffset().total_seconds() != 0):
                raise ValueError
            snapshot = self.directory / state.snapshot_path
            if snapshot.stat().st_size > MAX_DATASET_BYTES:
                raise ValueError
            if git_blob_sha(snapshot.read_bytes()) != state.blob_sha:
                raise ValueError
            return state
        except (InvalidData, ValueError, TypeError, AttributeError, OSError):
            raise StateError("invalid_local_state") from None

    @staticmethod
    def _atomic_write(path: Path, data: bytes):
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def save(self, state: SnapshotState, data: bytes | None = None):
        # Caller holds lock. Snapshot durable first, pointer last (single commit point).
        target = self.directory / state.snapshot_path
        if data is not None:
            if git_blob_sha(data) != state.blob_sha:
                raise StateError("state_blob_mismatch")
            if not target.exists():
                self._atomic_write(target, data)
            elif target.read_bytes() != data:
                raise StateError("snapshot_conflict")
        self._atomic_write(self.directory / "state.json",
                           (json.dumps(asdict(state), sort_keys=True, indent=2) + "\n").encode())
