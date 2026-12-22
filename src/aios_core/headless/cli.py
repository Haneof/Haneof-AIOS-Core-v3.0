"""Command-line entrypoint for one writable AIOS Core headless process."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any

from aios_core.runtime.background_attempt import (
    BackgroundModelAttemptBlocked,
    BackgroundModelExecutionInDoubt,
    BackgroundModelResponsePending,
)
from aios_core.runtime.turn_execution import (
    TurnAlreadyCompleted,
    TurnExecutionInDoubt,
    TurnInputConflict,
)
from aios_core.storage.sqlite_store import StoreError

from .core import (
    HeadlessConfig,
    HeadlessConfigurationError,
    HeadlessCore,
    HeadlessWriterBusy,
    load_model_handler,
    probe_writer_lease,
)
from .recovery import (
    RecoveryError,
    backup_world,
    rebuild_index,
    recovery_status,
    restore_world,
)


def _iso_time(raw: str | None) -> datetime:
    if raw is None:
        return datetime.now(timezone.utc)
    text = raw.strip()
    if not text:
        raise ValueError("timestamp must not be blank")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def _json_value(raw: str) -> Any:
    if raw.startswith("@"):
        return json.loads(Path(raw[1:]).read_text(encoding="utf-8"))
    return json.loads(raw)


def _emit(value: Any, *, stream: Any = None) -> None:
    # Resolve sys.stdout at call time (not import time) so stream redirection —
    # including pytest's capsys — is honoured.
    if stream is None:
        stream = sys.stdout
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str), file=stream)
    # Flush immediately: stdout redirected to a file is block buffered, and a
    # supervisor (or a killed process) would otherwise lose the most recent
    # lines — the G-3 probe watched serve_cycle lines sit unflushed for 60 s.
    stream.flush()


def _summarize_dimension_result(value: Any) -> Any:
    """Return a compact, stable JSON shape for a dimension-summary result.

    ``None`` means the caller skipped dimension summaries; a dict is the
    "handler not configured" skip note; otherwise ``value`` is the scheduler's
    ``SummaryScheduleResult`` and only its counts are exposed.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        return dict(value)
    return {
        "attempted": len(getattr(value, "attempted_jobs", ())),
        "commits": len(getattr(value, "commits", ())),
        "skipped_unchanged": len(getattr(value, "skipped_unchanged", ())),
        "skipped_empty": len(getattr(value, "skipped_empty", ())),
        "truncated": bool(getattr(value, "truncated", False)),
    }


def _global_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aios-core-headless",
        description="Minimal installable headless wrapper around AIOS FusedTurnRuntime.",
    )
    parser.add_argument(
        "--world",
        default=os.getenv("AIOS_WORLD_PATH"),
        help="Persistent SQLite World path (or AIOS_WORLD_PATH).",
    )
    parser.add_argument(
        "--index",
        default=os.getenv("AIOS_INDEX_PATH"),
        help="Rebuildable search-index SQLite path; defaults beside World.",
    )
    parser.add_argument(
        "--lock",
        default=os.getenv("AIOS_LOCK_PATH"),
        help=(
            "Validation-only writer lease path; if supplied it must equal "
            "<canonical-world>.writer.lock (or AIOS_LOCK_PATH)."
        ),
    )
    parser.add_argument(
        "--subject",
        default=os.getenv("AIOS_SUBJECT_ID", "user_1"),
        help="Runtime subject id.",
    )
    parser.add_argument(
        "--model-handler",
        default=os.getenv("AIOS_MODEL_HANDLER"),
        help="Existing ModelHandler as module:attribute (or AIOS_MODEL_HANDLER).",
    )
    parser.add_argument(
        "--round-summary-handler",
        default=os.getenv("AIOS_ROUND_SUMMARY_HANDLER"),
        help="Optional existing round-summary callable as module:attribute.",
    )
    parser.add_argument(
        "--dimension-summary-handler",
        default=os.getenv("AIOS_DIMENSION_SUMMARY_HANDLER"),
        help="Optional existing dimension-summary callable as module:attribute.",
    )

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Open the configured World and report operational status.")
    sub.add_parser(
        "recovery-status",
        help="Inspect World/schema/index recovery state without invoking a model provider.",
    )
    sub.add_parser(
        "lease-probe",
        help="Inspect the writer lease without starting Core or creating its lock file.",
    )
    sub.add_parser(
        "rebuild-index",
        help="Rebuild the non-authoritative search projection atomically from World truth.",
    )
    backup = sub.add_parser(
        "backup",
        help="Create a coherent SQLite online-backup snapshot of the World.",
    )
    backup.add_argument("--to", required=True, dest="backup_to")
    restore = sub.add_parser(
        "restore",
        help="Restore a backup into the new --world path; existing Worlds are never overwritten.",
    )
    restore.add_argument("--from-backup", required=True, dest="restore_from")

    turn = sub.add_parser("turn", help="Submit one ordinary user turn.")
    turn.add_argument("--session", required=True)
    turn.add_argument("--turn-index", required=True, type=int)
    turn.add_argument("--text", required=True)
    turn.add_argument("--at", help="Aware ISO-8601 occurrence time; defaults to now.")
    turn.add_argument("--token-budget", type=int)

    ingest = sub.add_parser("ingest", help="Ingest one external reality fact.")
    ingest.add_argument(
        "--adapter-json",
        required=True,
        help="SourceAdapterSpec JSON, or @path to a JSON file.",
    )
    ingest.add_argument(
        "--record-json",
        required=True,
        help="RealityRecord JSON, or @path to a JSON file.",
    )

    due = sub.add_parser("due", help="Process bounded existing Wake/Review due work.")
    due.add_argument("--at", help="Aware ISO-8601 processing time; defaults to now.")
    due.add_argument("--max-wakes", type=int, default=8)
    due.add_argument("--skip-periodic-review", action="store_true")
    due.add_argument("--skip-dimension-summaries", action="store_true")
    due.add_argument("--token-budget", type=int)

    serve = sub.add_parser(
        "serve",
        help=(
            "Run the maintenance scheduler loop: dispatch due wakes, run periodic "
            "review and semantic dimension summaries on a fixed interval."
        ),
    )
    serve.add_argument(
        "--interval",
        type=float,
        default=300.0,
        help="Seconds to sleep between maintenance cycles (default: 300).",
    )
    serve.add_argument(
        "--max-cycles",
        type=int,
        default=0,
        help="Stop after N cycles; 0 (default) runs until interrupted.",
    )
    serve.add_argument("--max-wakes", type=int, default=8)
    serve.add_argument("--skip-periodic-review", action="store_true")
    serve.add_argument("--skip-dimension-summaries", action="store_true")
    serve.add_argument("--token-budget", type=int)

    inspect_turn = sub.add_parser(
        "inspect-turn",
        help="Inspect durable user-turn recovery state without provider invocation.",
    )
    inspect_turn.add_argument("--session", required=True)
    inspect_turn.add_argument("--turn-index", required=True, type=int)
    inspect_turn.add_argument("--text", required=True)
    inspect_turn.add_argument("--at", required=True)

    return parser


def _build_recovery_config(args: argparse.Namespace) -> HeadlessConfig:
    if not args.world:
        raise HeadlessConfigurationError(
            "persistent World path is required via --world or AIOS_WORLD_PATH"
        )
    return HeadlessConfig(
        world_path=Path(args.world),
        index_path=None if not args.index else Path(args.index),
        lock_path=None if not args.lock else Path(args.lock),
        subject_id=args.subject,
    )


def _warn_on_missing_summary_handlers(
    round_summary_handler: Any,
    dimension_summary_handler: Any,
) -> None:
    """总结 handler 缺省时显式告警，不允许分层记忆静默空转。

    分层记忆（轮总结 → 日/周/月/季/半年/年 → 3年/5年/10年，见
    ``summaries/scheduler.py`` 的 ``SummaryScale`` 阶梯）完全由这两个 handler
    驱动。二者为 None 时 Core 会安静地不产生任何 SUMMARY：

    * ``recent_turns`` 只保留最近 ``recent_turn_limit`` 轮，滑出后模型看不到原话；
    * 又没有总结可看，于是「上下文耗尽后靠上层总结接上」的连续性直接断掉。

    Core 允许 None 是合理的架构自由（不绑定具体模型），但**生产入口**必须把
    这个降级说出来。否则表现就是「AI 记不住」，而使用者无从判断是模型不行、
    还是根本没配。属于观测缺失，不是功能缺失。
    """

    missing: list[str] = []
    if round_summary_handler is None:
        missing.append("--round-summary-handler")
    if dimension_summary_handler is None:
        missing.append("--dimension-summary-handler")
    if not missing:
        return

    print(
        "[aios-core] WARNING: 未提供 "
        + " / ".join(missing)
        + "，分层记忆将不会产生任何 SUMMARY。"
        "recent_turns 滑出窗口后，模型既看不到原始对话、也没有总结可读，"
        "长会话连续性会断档。若这是有意的轻量运行，可忽略本提示。",
        file=sys.stderr,
    )


def _build_core(args: argparse.Namespace) -> HeadlessCore:
    if not args.world:
        raise HeadlessConfigurationError(
            "persistent World path is required via --world or AIOS_WORLD_PATH"
        )
    if not args.model_handler:
        raise HeadlessConfigurationError(
            "model adapter is required via --model-handler or AIOS_MODEL_HANDLER"
        )
    model_handler = load_model_handler(args.model_handler)
    round_summary = (
        None
        if not args.round_summary_handler
        else load_model_handler(args.round_summary_handler)
    )
    dimension_summary = (
        None
        if not args.dimension_summary_handler
        else load_model_handler(args.dimension_summary_handler)
    )

    _warn_on_missing_summary_handlers(
        round_summary,
        dimension_summary or getattr(model_handler, "summarize_dimension", None),
    )

    return HeadlessCore(
        config=HeadlessConfig(
            world_path=Path(args.world),
            index_path=None if not args.index else Path(args.index),
            lock_path=None if not args.lock else Path(args.lock),
            subject_id=args.subject,
        ),
        model_handler=model_handler,
        round_summary_handler=round_summary,
        dimension_summary_handler=dimension_summary,
    )


def _raise_keyboard_interrupt(signum: int, frame: Any) -> None:
    """Serve-loop signal handler: turn SIGTERM/SIGINT into KeyboardInterrupt.

    The loop already treats KeyboardInterrupt as a clean stop — ``core.stop()``
    runs via the ``with core:`` exit in ``_run`` — so converting the signal
    gives SIGTERM the same graceful path as Ctrl-C instead of an abrupt
    process kill with no ``stop()`` (G-3 probe finding N-1).
    """
    raise KeyboardInterrupt


def _install_serve_signal_handlers() -> dict[int, Any]:
    """Install SIGTERM/SIGINT -> KeyboardInterrupt handlers for the serve loop.

    Returns the previous handlers so the caller can restore them. Signal
    handlers can only be installed in the main thread; anywhere else this is
    a no-op returning an empty mapping.
    """
    if threading.current_thread() is not threading.main_thread():
        return {}
    previous: dict[int, Any] = {}
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            previous[signum] = signal.getsignal(signum)
            signal.signal(signum, _raise_keyboard_interrupt)
        except (ValueError, OSError, RuntimeError):
            pass
    return previous


def _restore_signal_handlers(previous: dict[int, Any]) -> None:
    """Restore the signal handlers saved by ``_install_serve_signal_handlers``."""
    if threading.current_thread() is not threading.main_thread():
        return
    for signum, handler in previous.items():
        try:
            signal.signal(signum, handler)
        except (ValueError, OSError, RuntimeError):
            pass


def _run_serve(core: HeadlessCore, args: argparse.Namespace) -> dict[str, Any]:
    """Run the maintenance loop until interrupted or ``--max-cycles`` is reached.

    Each cycle dispatches due wakes, runs periodic review and (unless skipped)
    the semantic dimension-summary ladder. One line of JSON is emitted per cycle
    so a supervisor (systemd / Task Scheduler / cron wrapper) can follow progress.
    """
    import time

    cycles = 0
    total_wakes = 0
    total_reviews = 0
    total_dimension_commits = 0
    interrupted = False
    previous_handlers = _install_serve_signal_handlers()
    try:
        try:
            while True:
                if args.max_cycles and cycles >= args.max_cycles:
                    break
                moment = datetime.now(timezone.utc)
                result = core.process_due_work(
                    now=moment,
                    max_wakes=args.max_wakes,
                    include_periodic_review=not args.skip_periodic_review,
                    include_dimension_summaries=not args.skip_dimension_summaries,
                    token_budget=args.token_budget,
                )
                cycles += 1
                total_wakes += len(result.wakes)
                if result.periodic_review is not None:
                    total_reviews += 1
                dimension = _summarize_dimension_result(result.dimension_summaries)
                if isinstance(dimension, dict):
                    total_dimension_commits += int(dimension.get("commits", 0) or 0)
                _emit(
                    {
                        "status": "serve_cycle",
                        "cycle": cycles,
                        "at": moment.isoformat(),
                        "wakes": len(result.wakes),
                        "periodic_review": result.periodic_review is not None,
                        "dimension_summaries": dimension,
                    }
                )
                if args.max_cycles and cycles >= args.max_cycles:
                    break
                time.sleep(max(float(args.interval), 0.0))
        except KeyboardInterrupt:
            interrupted = True
    finally:
        _restore_signal_handlers(previous_handlers)
    return {
        "status": "serve_stopped",
        "interrupted": interrupted,
        "cycles": cycles,
        "total_wakes": total_wakes,
        "total_periodic_reviews": total_reviews,
        "total_dimension_commits": total_dimension_commits,
    }


def _run(args: argparse.Namespace) -> dict[str, Any]:
    if args.command in {
        "recovery-status",
        "lease-probe",
        "rebuild-index",
        "backup",
        "restore",
    }:
        config = _build_recovery_config(args)
        if args.command == "lease-probe":
            if config.lock_path is None:
                raise HeadlessConfigurationError(
                    "canonical writer lease path is unavailable"
                )
            return probe_writer_lease(config.lock_path)
        if args.command == "recovery-status":
            return recovery_status(config)
        if args.command == "rebuild-index":
            return rebuild_index(config)
        if args.command == "backup":
            return backup_world(config, args.backup_to)
        if args.command == "restore":
            return restore_world(config, args.restore_from)
        raise RuntimeError(f"unsupported recovery command: {args.command}")

    core = _build_core(args)
    with core:
        if args.command == "status":
            return core.status()

        if args.command == "serve":
            return _run_serve(core, args)

        if args.command == "turn":
            result = core.submit_user_turn(
                session_id=args.session,
                turn_index=args.turn_index,
                user_input=args.text,
                occurred_at=_iso_time(args.at),
                token_budget=args.token_budget,
            )
            return {
                "status": "turn_completed",
                "response": result.runtime.response,
                "silenced": result.runtime.silenced,
                "termination_reason": result.runtime.termination_reason,
                "model_rounds": result.runtime.model_rounds,
                "world_revision": result.conversation_commit.world_revision,
                "user_observation_id": result.conversation_commit.user_observation_id,
                "assistant_observation_id": result.conversation_commit.assistant_observation_id,
                "idempotent_replay": result.conversation_commit.idempotent_replay,
                "summary_error": result.continuity_summary_error,
                "summary_commits": len(result.continuity_summary_commits),
            }

        if args.command == "ingest":
            adapter = _json_value(args.adapter_json)
            record = _json_value(args.record_json)
            if not isinstance(adapter, dict) or not isinstance(record, dict):
                raise ValueError("adapter-json and record-json must decode to JSON objects")
            receipt = core.ingest_external_fact(adapter=adapter, record=record)
            return {
                "status": "fact_ingested",
                "receipt_type": type(receipt).__name__,
                **asdict(receipt),
            }

        if args.command == "due":
            result = core.process_due_work(
                now=_iso_time(args.at),
                max_wakes=args.max_wakes,
                include_periodic_review=not args.skip_periodic_review,
                include_dimension_summaries=not args.skip_dimension_summaries,
                token_budget=args.token_budget,
            )
            wakes = [
                {
                    "wake_id": item.wake.wake_id,
                    "revision": item.wake.revision,
                    "state": item.wake.state,
                    "delivery_response": item.delivery_response,
                    "delivery_suppressed": item.delivery_suppressed,
                    "termination_reason": (
                        None
                        if item.runtime is None
                        else item.runtime.termination_reason
                    ),
                }
                for item in result.wakes
            ]
            review = None
            if result.periodic_review is not None:
                item = result.periodic_review
                review = {
                    "review_id": item.request.review_id,
                    "wake_id": item.wake.wake_id,
                    "revision": item.wake.revision,
                    "state": item.wake.state,
                    "termination_reason": (
                        None
                        if item.runtime is None
                        else item.runtime.termination_reason
                    ),
                }
            status = core.status()
            return {
                "status": "due_processed",
                "wakes": wakes,
                "periodic_review": review,
                "dimension_summaries": _summarize_dimension_result(
                    result.dimension_summaries
                ),
                "world_revision": status["world_revision"],
                "index_watermark": status["index_watermark"],
            }

        if args.command == "inspect-turn":
            runtime = core.runtime
            if runtime is None:
                raise RuntimeError("headless Core is not started")
            inspection = runtime.inspect_turn_execution(
                session_id=args.session,
                turn_index=args.turn_index,
                user_input=args.text,
                occurred_at=_iso_time(args.at),
            )
            return {
                "status": "turn_inspected",
                "execution_id": inspection.execution_id,
                "state": inspection.state,
                "recovery_disposition": inspection.recovery_disposition,
                "retry_authorized": inspection.retry_authorized,
                "retry_count": inspection.retry_count,
                "reconciliation_evidence": inspection.reconciliation_evidence,
                "assistant_ref": (
                    None
                    if inspection.assistant_ref is None
                    else inspection.assistant_ref.model_dump(mode="json")
                ),
                "model_attempts": [
                    {
                        "attempt_id": attempt.attempt_id,
                        "state": attempt.state,
                        "work_kind": attempt.work_kind,
                        "model_round_index": attempt.model_round_index,
                        "provider": attempt.provider,
                        "model": attempt.model,
                        "provider_request_id": attempt.provider_request_id,
                        "recovery_disposition": attempt.recovery_disposition,
                    }
                    for attempt in inspection.model_attempts
                ],
            }

    raise RuntimeError(f"unsupported command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = _global_parser()
    args = parser.parse_args(argv)
    try:
        _emit(_run(args))
        return 0
    except HeadlessConfigurationError as exc:
        _emit(
            {"status": "configuration_error", "error": str(exc)},
            stream=sys.stderr,
        )
        return 2
    except HeadlessWriterBusy as exc:
        _emit({"status": "writer_busy", "error": str(exc)}, stream=sys.stderr)
        return 3
    except (
        TurnExecutionInDoubt,
        BackgroundModelAttemptBlocked,
        BackgroundModelExecutionInDoubt,
        BackgroundModelResponsePending,
        TimeoutError,
    ) as exc:
        _emit(
            {
                "status": "reconciliation_required",
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            stream=sys.stderr,
        )
        return 4
    except TurnAlreadyCompleted as exc:
        _emit(
            {
                "status": "turn_already_completed",
                "state": exc.state,
                "assistant_ref": (
                    None
                    if exc.assistant_ref is None
                    else exc.assistant_ref.model_dump(mode="json")
                ),
            },
            stream=sys.stderr,
        )
        return 5
    except TurnInputConflict as exc:
        _emit(
            {
                "status": "turn_input_conflict",
                "error": str(exc),
            },
            stream=sys.stderr,
        )
        return 6
    except StoreError as exc:
        _emit(
            {
                "status": "storage_error",
                "error_code": str(exc.code),
                "error": str(exc),
                "context": getattr(exc, "context", None),
            },
            stream=sys.stderr,
        )
        return 7
    except RecoveryError as exc:
        _emit(
            {
                "status": "recovery_error",
                "error": str(exc),
            },
            stream=sys.stderr,
        )
        return 9
    except (ValueError, TypeError, OSError) as exc:
        _emit(
            {
                "status": "operation_error",
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            stream=sys.stderr,
        )
        return 8


if __name__ == "__main__":
    raise SystemExit(main())
