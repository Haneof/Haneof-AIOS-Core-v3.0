"""Minimal process/lifecycle wrapper for the existing AIOS Core runtime.

This module deliberately owns no cognition, truth, scheduling policy, attempt ledger,
or conversation history. It opens the existing SQLite World, rebuildable search
projection and FusedTurnRuntime, then keeps one OS-level writer lease for the lifetime
of the process.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import errno
import importlib
import json
import os
from pathlib import Path
import socket
from typing import Any, Callable, Mapping

from aios_core.contracts.time import as_utc
from aios_core.ingest.reality import (
    IngestFailureReceipt,
    IngestReceipt,
    RealityRecord,
    SourceAdapterSpec,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.query.vector_index import EmbeddingProvider, WorldVectorIndex
from aios_core.runtime.cognitive_runtime import ModelHandler
from aios_core.runtime.turn_runtime import (
    FusedTurnResult,
    FusedTurnRuntime,
    PeriodicReviewRunResult,
    WakeDispatchRunResult,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore


class HeadlessConfigurationError(ValueError):
    """The process cannot start with the requested headless configuration."""


class HeadlessWriterBusy(RuntimeError):
    """Another live process already owns the configured World writer lease."""


def _read_writer_lease_holder(handle: Any) -> tuple[int | None, str | None]:
    """Read diagnostic holder metadata without changing the lease file."""
    try:
        handle.seek(0)
        metadata = json.loads(handle.read())
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, None
    if not isinstance(metadata, dict):
        return None, None
    pid = metadata.get("pid")
    host = metadata.get("host")
    return (
        pid if type(pid) is int else None,
        host if isinstance(host, str) else None,
    )


def probe_writer_lease(
    lock_path: str | os.PathLike[str],
) -> dict[str, bool | int | str | None]:
    """Inspect an existing writer lease without creating or modifying its file.

    A successful non-blocking lock attempt is released immediately. Contention
    means another live process owns the OS lock; its JSON metadata is diagnostic
    only and is read on a best-effort basis.
    """
    path = Path(lock_path)
    try:
        handle = path.open("rb")
    except FileNotFoundError:
        return {
            "held_by_other": False,
            "holder_pid": None,
            "holder_host": None,
        }

    try:
        if os.name == "nt":
            import msvcrt

            # acquire() creates a one-byte file before locking; an existing empty
            # file therefore cannot represent a lease held by this implementation.
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                return {
                    "held_by_other": False,
                    "holder_pid": None,
                    "holder_host": None,
                }
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                pid, host = _read_writer_lease_holder(handle)
                return {
                    "held_by_other": True,
                    "holder_pid": pid,
                    "holder_host": host,
                }
            # msvcrt.locking advances the descriptor position, so mirror
            # release() and seek back to the locked byte before unlocking.
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN}:
                    pid, host = _read_writer_lease_holder(handle)
                    return {
                        "held_by_other": True,
                        "holder_pid": pid,
                        "holder_host": host,
                    }
                raise
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

        return {
            "held_by_other": False,
            "holder_pid": None,
            "holder_host": None,
        }
    finally:
        handle.close()


def load_model_handler(spec: str) -> ModelHandler:
    """Load an existing AIOS ModelHandler from a module:attribute reference.

    The referenced object is the normal CognitiveRuntime callable:
    RuntimeSnapshot -> ModelDirective. Provider choice and credentials stay in
    that adapter; the headless process does not make a provider constitutional.
    """

    if not isinstance(spec, str) or not spec.strip():
        raise HeadlessConfigurationError("model handler must be module:attribute")
    module_name, separator, attribute_name = spec.strip().partition(":")
    if not separator or not module_name or not attribute_name:
        raise HeadlessConfigurationError("model handler must be module:attribute")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise HeadlessConfigurationError(
            f"cannot import model handler module {module_name!r}: {exc}"
        ) from exc
    try:
        handler = getattr(module, attribute_name)
    except AttributeError as exc:
        raise HeadlessConfigurationError(
            f"model handler attribute {attribute_name!r} not found in {module_name!r}"
        ) from exc
    if not callable(handler):
        raise HeadlessConfigurationError("configured model handler is not callable")
    return handler


@dataclass(frozen=True, slots=True)
class HeadlessConfig:
    world_path: Path
    index_path: Path | None = None
    lock_path: Path | None = None
    subject_id: str = "user_1"
    vector_index_enabled: bool = False
    vector_index_path: Path | None = None

    def __post_init__(self) -> None:
        world = Path(self.world_path).expanduser().resolve()
        if world.exists() and world.is_dir():
            raise HeadlessConfigurationError("world_path must be a SQLite file path")
        subject = self.subject_id.strip() if isinstance(self.subject_id, str) else ""
        if not subject:
            raise HeadlessConfigurationError("subject_id must not be blank")
        index = (
            Path(self.index_path).expanduser().resolve()
            if self.index_path is not None
            else Path(str(world) + ".search.sqlite")
        )
        # Writer exclusion identity is derived exclusively from the canonical
        # durable World identity. A diagnostic/configuration pathname must never
        # be able to select a second OS lease for the same World.
        lock = Path(str(world) + ".writer.lock")
        if self.lock_path is not None:
            requested_lock = Path(
                os.path.abspath(os.path.expanduser(str(self.lock_path)))
            )
            if requested_lock != lock:
                raise HeadlessConfigurationError(
                    "lock_path is validation-only and must equal the canonical "
                    f"World writer lease path: {lock}"
                )
        if index == world:
            raise HeadlessConfigurationError("index_path must not equal world_path")
        if lock in {world, index}:
            raise HeadlessConfigurationError("lock_path must not overlap SQLite files")
        vector_path = (
            Path(self.vector_index_path).expanduser().resolve()
            if self.vector_index_path is not None
            else Path(str(world) + ".vector.sqlite")
        )
        if vector_path in {world, index, lock}:
            raise HeadlessConfigurationError("vector_index_path must not overlap World, search, or lease files")
        object.__setattr__(self, "world_path", world)
        object.__setattr__(self, "index_path", index)
        object.__setattr__(self, "lock_path", lock)
        object.__setattr__(self, "subject_id", subject)
        object.__setattr__(self, "vector_index_path", vector_path)
        if type(self.vector_index_enabled) is not bool:
            raise HeadlessConfigurationError("vector_index_enabled must be boolean")


class _WriterLease:
    """Crash-safe advisory process lease; the lock file is never World truth."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file: Any | None = None
        self._metadata: dict[str, Any] | None = None

    def acquire(self) -> None:
        if self._file is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write("\n")
                    handle.flush()
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise HeadlessWriterBusy(
                        f"World writer already active: {self.path}"
                    ) from exc
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in {errno.EACCES, errno.EAGAIN}:
                        raise HeadlessWriterBusy(
                            f"World writer already active: {self.path}"
                        ) from exc
                    raise

            metadata = {
                "kind": "aios-headless-writer-lease-v1",
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "world_lock_path": str(self.path),
            }
            # Metadata is diagnostic only. Never use it to decide World state.
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(metadata, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            self._metadata = metadata
        except Exception:
            handle.close()
            raise
        self._file = handle

    def release(self) -> None:
        handle = self._file
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
            self._file = None
            self._metadata = None

    @property
    def holder(self) -> dict[str, int | str | None]:
        metadata = self._metadata or {}
        return {
            "pid": metadata.get("pid"),
            "host": metadata.get("host"),
        }

    @property
    def held(self) -> bool:
        return self._file is not None


@dataclass(frozen=True, slots=True)
class DueWorkResult:
    wakes: tuple[WakeDispatchRunResult, ...]
    periodic_review: PeriodicReviewRunResult | None
    # Semantic dimension summaries (DAY/WEEK/MONTH/... ladder). ``None`` when the
    # caller asked to skip them; a small ``{"skipped": ...}`` mapping when the
    # runtime has no ``dimension_summary_handler`` configured. Otherwise this is
    # the scheduler's ``SummaryScheduleResult``.
    dimension_summaries: Any | None = None


class HeadlessCore:
    """One writable process bound to the already-existing AIOS FusedTurnRuntime."""

    def __init__(
        self,
        *,
        config: HeadlessConfig,
        model_handler: ModelHandler,
        round_summary_handler: Callable[[Any], str] | None = None,
        dimension_summary_handler: Callable[[Any], str] | None = None,
        source_admission: Callable[[str, str, dict[str, Any]], bool] | None = None,
        vector_provider: EmbeddingProvider | None = None,
    ) -> None:
        if not callable(model_handler):
            raise HeadlessConfigurationError("model_handler must be callable")
        self.config = config
        self.model_handler = model_handler
        self.round_summary_handler = round_summary_handler
        if dimension_summary_handler is not None:
            self.dimension_summary_handler = dimension_summary_handler
        else:
            discovered = getattr(model_handler, "summarize_dimension", None)
            self.dimension_summary_handler = discovered if callable(discovered) else None
        self.source_admission = source_admission
        self.vector_provider = vector_provider
        self.vector_index: WorldVectorIndex | None = None
        self._lease = _WriterLease(config.lock_path)
        self.store: SQLiteWorldStore | None = None
        self.index: WorldSearchIndex | None = None
        self.runtime: FusedTurnRuntime | None = None

    def start(self) -> "HeadlessCore":
        if self.runtime is not None:
            return self
        self._lease.acquire()
        try:
            self.config.world_path.parent.mkdir(parents=True, exist_ok=True)
            self.config.index_path.parent.mkdir(parents=True, exist_ok=True)
            store = SQLiteWorldStore(self.config.world_path)
            index = WorldSearchIndex(self.config.index_path, store=store)
            index.catch_up()
            vector_index = None
            if self.config.vector_index_enabled and self.vector_provider is not None:
                try:
                    self.config.vector_index_path.parent.mkdir(parents=True, exist_ok=True)
                    vector_index = WorldVectorIndex(
                        self.config.vector_index_path,
                        store=store,
                        provider=self.vector_provider,
                    )
                    vector_index.catch_up()
                except Exception:
                    # Semantic projection is optional: keyword recall remains available.
                    vector_index = None
            durable_extractor = getattr(self.model_handler, "extract_durable_facts", None)
            runtime = FusedTurnRuntime(
                store=store,
                index=index,
                vector_index=vector_index,
                subject_id=self.config.subject_id,
                model_handler=self.model_handler,
                round_summary_handler=self.round_summary_handler,
                dimension_summary_handler=self.dimension_summary_handler,
                source_admission=self.source_admission,
                durable_fact_extractor=(
                    durable_extractor if callable(durable_extractor) else None
                ),
            )
            self.store = store
            self.index = index
            self.vector_index = vector_index
            self.runtime = runtime
            return self
        except Exception:
            self.store = None
            self.index = None
            self.vector_index = None
            self.runtime = None
            self._lease.release()
            raise

    def stop(self) -> None:
        try:
            if self.index is not None:
                # World writes are transactional already. Catch rebuildable
                # projections up before relinquishing the single-writer lease.
                self.index.catch_up()
            if self.vector_index is not None:
                self.vector_index.catch_up()
        finally:
            self.runtime = None
            self.index = None
            self.vector_index = None
            self.store = None
            self._lease.release()

    def __enter__(self) -> "HeadlessCore":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

    def _require_started(
        self,
    ) -> tuple[SQLiteWorldStore, WorldSearchIndex, FusedTurnRuntime]:
        if self.store is None or self.index is None or self.runtime is None:
            raise RuntimeError("headless Core is not started")
        return self.store, self.index, self.runtime

    def status(self) -> dict[str, Any]:
        store, index, _runtime = self._require_started()
        return {
            "status": "ready",
            "subject_id": self.config.subject_id,
            "world_path": str(self.config.world_path),
            "index_path": str(self.config.index_path),
            "world_revision": int(store.current_world_revision()),
            "index_watermark": int(index.watermark()),
            "index_lag": int(index.lag()),
            "vector_index_enabled": self.vector_index is not None,
            "vector_index_lag": int(self.vector_index.lag()) if self.vector_index is not None else None,
            "writer_lease_holder": self._lease.holder,
        }

    def submit_user_turn(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
        token_budget: int | None = None,
    ) -> FusedTurnResult:
        _store, _index, runtime = self._require_started()
        return runtime.run_turn(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=as_utc(occurred_at, "occurred_at"),
            token_budget=token_budget,
        )

    def ingest_external_fact(
        self,
        *,
        adapter: SourceAdapterSpec | Mapping[str, Any],
        record: RealityRecord | Mapping[str, Any],
    ) -> IngestReceipt | IngestFailureReceipt:
        _store, _index, runtime = self._require_started()
        spec = (
            adapter
            if isinstance(adapter, SourceAdapterSpec)
            else SourceAdapterSpec.model_validate(dict(adapter))
        )
        if isinstance(record, RealityRecord):
            return runtime.reality_ingest.ingest_record(spec, record)
        return runtime.reality_ingest.ingest_mapping(spec, dict(record))

    def process_due_work(
        self,
        *,
        now: datetime,
        max_wakes: int = 8,
        include_periodic_review: bool = True,
        include_dimension_summaries: bool = True,
        token_budget: int | None = None,
    ) -> DueWorkResult:
        if type(max_wakes) is not int or max_wakes < 0:
            raise ValueError("max_wakes must be a non-negative integer")
        _store, _index, runtime = self._require_started()
        moment = as_utc(now, "now")
        wakes: list[WakeDispatchRunResult] = []
        for _ in range(max_wakes):
            result = runtime.dispatch_next_pending_wake(
                now=moment,
                token_budget=token_budget,
            )
            if result is None:
                break
            wakes.append(result)
        review = (
            runtime.run_periodic_review(now=moment, token_budget=token_budget)
            if include_periodic_review
            else None
        )
        dimension_summaries: Any | None = None
        if include_dimension_summaries:
            # ``run_due_dimension_summaries`` raises RuntimeError when no
            # dimension_summary_handler is configured (lightweight runs). That is
            # an expected configuration state, not a maintenance failure: record
            # it as a visible skip instead of crashing the whole due cycle.
            try:
                dimension_summaries = runtime.run_due_dimension_summaries(now=moment)
            except RuntimeError as exc:
                dimension_summaries = {"skipped": True, "reason": str(exc)}
        return DueWorkResult(
            wakes=tuple(wakes),
            periodic_review=review,
            dimension_summaries=dimension_summaries,
        )
