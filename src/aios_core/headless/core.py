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
import logging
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
from aios_core.proactive.rules import ProactiveUserRules, step0_for_dimension
from aios_core.proactive.trigger import (
    DimensionChangeTriggerService,
    DimensionTriggerConfig,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelHandler
from aios_core.runtime.turn_runtime import (
    FusedTurnResult,
    FusedTurnRuntime,
    PeriodicReviewRunResult,
    WakeDispatchRunResult,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.wake.service import Step0GateInput


_LOGGER = logging.getLogger(__name__)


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
    # Step-1 hybrid recall (optimisation plan §5 step 1). On by default
    # (step-1 go-live): the local embedding model loads at startup and
    # live turns use hybrid recall. Point vector_cache_dir at a
    # pre-populated fastembed cache (or seed fastembed's default cache)
    # so startup does not need a model download; without a usable model
    # the build fails soft to keyword-only. Any build failure degrades
    # to keyword-only; it never fails startup. Set
    # vector_index_enabled=False to run keyword-only.
    vector_index_enabled: bool = True
    vector_index_path: Path | None = None
    vector_cache_dir: Path | None = None
    # Step-2/3 diffusion enrichment (optimisation plan §5 steps 2–3). On
    # by default: live turns enrich the hybrid recall with weighted
    # activation diffusion over the hyperlink graph. The traverser is
    # built lazily by the runtime and rebuilt whenever the world
    # revision moves; a failed build degrades to no diffusion and
    # never fails startup. Set diffusion_enabled=False to run without
    # diffusion enrichment.
    diffusion_enabled: bool = True
    # Step-4 proactive contact (optimisation plan §5 step 4). Off by
    # default: nothing proactively contacts the user until they turn it
    # on and pick a channel. The trigger is mechanical (per-dimension
    # arrival rate vs its own history); the resident model judges
    # contact-or-not after dispatch; the user rules gate delivery at
    # Step-0. ``proactive_rules=None`` means default rules;
    # ``proactive_trigger_config=None`` means default trigger params.
    proactive_enabled: bool = False
    proactive_rules: ProactiveUserRules | None = None
    proactive_trigger_config: DimensionTriggerConfig | None = None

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
        vector_index = (
            Path(self.vector_index_path).expanduser().resolve()
            if self.vector_index_path is not None
            else Path(str(index) + ".vector")
        )
        if vector_index in {world, index, lock}:
            raise HeadlessConfigurationError(
                "vector_index_path must not overlap world/index/lock paths"
            )
        vector_cache = (
            Path(self.vector_cache_dir).expanduser().resolve()
            if self.vector_cache_dir is not None
            else None
        )
        object.__setattr__(self, "world_path", world)
        object.__setattr__(self, "index_path", index)
        object.__setattr__(self, "lock_path", lock)
        object.__setattr__(self, "subject_id", subject)
        object.__setattr__(self, "vector_index_path", vector_index)
        object.__setattr__(self, "vector_cache_dir", vector_cache)
        object.__setattr__(
            self,
            "proactive_rules",
            (
                self.proactive_rules
                if self.proactive_rules is not None
                else ProactiveUserRules()
            ),
        )
        object.__setattr__(
            self,
            "proactive_trigger_config",
            (
                self.proactive_trigger_config
                if self.proactive_trigger_config is not None
                else DimensionTriggerConfig()
            ),
        )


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
    # Step-4 dimension-change trigger check. ``None`` when the caller asked
    # to skip it; a small ``{"skipped": ...}`` mapping when proactive
    # contact is disabled; otherwise the trigger run's status dict
    # (checked dimensions, signals raised, Wake receipts).
    dimension_trigger: Any | None = None


class HeadlessCore:
    """One writable process bound to the already-existing AIOS FusedTurnRuntime."""

    def __init__(
        self,
        *,
        config: HeadlessConfig,
        model_handler: ModelHandler,
        round_summary_handler: Callable[[Any], str] | None = None,
        dimension_summary_handler: Callable[[Any], str] | None = None,
    ) -> None:
        if not callable(model_handler):
            raise HeadlessConfigurationError("model_handler must be callable")
        self.config = config
        self.model_handler = model_handler
        self.round_summary_handler = round_summary_handler
        self.dimension_summary_handler = dimension_summary_handler
        self._lease = _WriterLease(config.lock_path)
        self.store: SQLiteWorldStore | None = None
        self.index: WorldSearchIndex | None = None
        self.vector_index: Any | None = None
        self.runtime: FusedTurnRuntime | None = None

    def _build_vector_index(
        self, store: SQLiteWorldStore, index: WorldSearchIndex
    ) -> Any | None:
        """Best-effort Step-1 vector index (optimisation plan §5 step 1).

        Any failure (optional dependency missing, model unavailable,
        corrupt sidecar) degrades to keyword-only: the headless process
        must never fail to start because the semantic index is down.
        """
        if not self.config.vector_index_enabled:
            return None
        try:
            from aios_core.query.vector_index import (
                FastEmbedProvider,
                WorldVectorIndex,
            )

            provider = FastEmbedProvider(
                cache_dir=(
                    str(self.config.vector_cache_dir)
                    if self.config.vector_cache_dir is not None
                    else None
                )
            )
            vector_index = WorldVectorIndex(
                self.config.vector_index_path,
                store=store,
                provider=provider,
            )
            vector_index.catch_up()
            return vector_index
        except Exception as exc:  # noqa: BLE001 - fail-soft by design
            _LOGGER.warning(
                "vector index unavailable, continuing keyword-only: %s", exc
            )
            return None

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
            vector_index = self._build_vector_index(store, index)
            durable_extractor = getattr(self.model_handler, "extract_durable_facts", None)
            runtime = FusedTurnRuntime(
                store=store,
                index=index,
                vector_index=vector_index,
                diffusion_enabled=self.config.diffusion_enabled,
                subject_id=self.config.subject_id,
                model_handler=self.model_handler,
                round_summary_handler=self.round_summary_handler,
                dimension_summary_handler=self.dimension_summary_handler,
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
                # World writes are transactional already. Catch the rebuildable
                # projection up before relinquishing the single-writer lease.
                self.index.catch_up()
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
        vector = self.vector_index
        runtime = self.runtime
        traverser = runtime.diffusion_traverser if runtime is not None else None
        trav_wm = traverser.index_watermark() if traverser is not None else None
        return {
            "status": "ready",
            "subject_id": self.config.subject_id,
            "world_path": str(self.config.world_path),
            "index_path": str(self.config.index_path),
            "world_revision": int(store.current_world_revision()),
            "index_watermark": int(index.watermark()),
            "index_lag": int(index.lag()),
            "vector_index_enabled": vector is not None,
            "vector_index_path": (
                str(self.config.vector_index_path)
                if vector is not None
                else None
            ),
            "vector_index_watermark": (
                int(vector.watermark()) if vector is not None else None
            ),
            "vector_index_lag": int(vector.lag()) if vector is not None else None,
            "diffusion_enabled": bool(self.config.diffusion_enabled),
            "diffusion_traverser_built": traverser is not None,
            "diffusion_traverser_world_revision": (
                trav_wm.world_revision if trav_wm is not None else None
            ),
            "diffusion_traverser_edges": (
                trav_wm.edges if trav_wm is not None else None
            ),
            "proactive_enabled": bool(self.config.proactive_enabled),
            "proactive_quiet_hours": (
                self.config.proactive_rules.quiet_hours_label()
            ),
            "proactive_pending_dimension_wakes": (
                sum(
                    1
                    for wake in runtime.wake_bus.pending_wakes()
                    if str(wake.rule_id).startswith(
                        DimensionChangeTriggerService.RULE_ID_PREFIX
                    )
                )
                if runtime is not None
                else 0
            ),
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
        include_dimension_trigger_check: bool = True,
        token_budget: int | None = None,
    ) -> DueWorkResult:
        if type(max_wakes) is not int or max_wakes < 0:
            raise ValueError("max_wakes must be a non-negative integer")
        store, index, runtime = self._require_started()
        moment = as_utc(now, "now")
        # Step-4 dimension-change trigger check (optimisation plan §5
        # step 4). Runs before dispatch so freshly raised Wakes can be
        # dispatched in this same cycle. Skipped entirely while
        # proactive contact is disabled.
        dimension_trigger: Any | None = None
        step0_provider = None
        if include_dimension_trigger_check:
            if not self.config.proactive_enabled:
                dimension_trigger = {
                    "skipped": True,
                    "reason": "proactive_disabled",
                }
            else:
                service = DimensionChangeTriggerService(
                    store=store,
                    wake_bus=runtime.wake_bus,
                    index=index,
                    subject_id=self.config.subject_id,
                )
                run = service.check_and_emit(
                    now=moment,
                    config=self.config.proactive_trigger_config,
                    rules=self.config.proactive_rules,
                )
                dimension_trigger = run.status_dict()

                def step0_provider(
                    wake,
                    *,
                    _rules=self.config.proactive_rules,
                    _now=moment,
                ):
                    # User rules gate delivery only for dimension-change
                    # Wakes; every other Wake kind keeps the default gate.
                    if (
                        str(wake.metadata.get("trigger_kind") or "")
                        != DimensionChangeTriggerService.TRIGGER_KIND
                    ):
                        return None
                    change = wake.metadata.get("dimension_change")
                    dimension_key = (
                        str(change.get("dimension_key"))
                        if isinstance(change, Mapping)
                        and change.get("dimension_key")
                        else ""
                    )
                    if not dimension_key:
                        return None
                    return step0_for_dimension(
                        _rules, dimension_key, now=_now
                    )

        wakes: list[WakeDispatchRunResult] = []
        for _ in range(max_wakes):
            result = runtime.dispatch_next_pending_wake(
                now=moment,
                step0_provider=step0_provider,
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
            dimension_trigger=dimension_trigger,
        )
