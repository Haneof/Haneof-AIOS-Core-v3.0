from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import SourceClass, WakeSource
from aios_core.contracts.refs import ObjectRef
from aios_core.headless import (
    HeadlessConfig,
    HeadlessConfigurationError,
    HeadlessCore,
    HeadlessWriterBusy,
)
from aios_core.headless.testing import deterministic_model_handler
from aios_core.headless.cli import main as headless_cli_main
from aios_core.ingest.reality import RealityRecord, SourceAdapterSpec
from aios_core.runtime import live_handler
from aios_core.runtime.background_attempt import BackgroundModelExecutionInDoubt
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_execution import TurnExecutionInDoubt
from aios_core.wake.service import WakeSignalRequest


UTC = timezone.utc
T0 = datetime(2026, 9, 24, 8, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)


class CountingHandler:
    def __init__(self, response: str = "ok") -> None:
        self.calls = 0
        self.response = response

    def __call__(self, _snapshot):
        self.calls += 1
        return ModelDirective(response=self.response)


def config(tmp_path):
    return HeadlessConfig(world_path=tmp_path / "world.sqlite")


def test_headless_start_turn_ingest_stop_restart_same_world(tmp_path):
    handler = deterministic_model_handler
    cfg = config(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="headless-test-source",
        source_kind="headless_test",
        dimension="dim:headless_test_fact",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="fact-1",
        occurred_at=T0,
        received_at=T0,
        value="durable external fact",
        modality="text",
    )

    with HeadlessCore(config=cfg, model_handler=handler) as first:
        receipt = first.ingest_external_fact(adapter=spec, record=record)
        result = first.submit_user_turn(
            session_id="headless-session",
            turn_index=1,
            user_input="hello",
            occurred_at=T1,
        )
        before = first.status()
        assert receipt.observation_id
        assert result.runtime.response == "HEADLESS_MECHANICAL_OK"
        assert before["world_revision"] == before["index_watermark"]
        assert first.runtime is not None
        meter_count = len(
            first.runtime.metering.list_model_calls(subject_id=cfg.subject_id)
        )
        assert meter_count == 1

    with HeadlessCore(config=cfg, model_handler=handler) as second:
        after = second.status()
        assert after["world_revision"] == before["world_revision"]
        assert after["index_watermark"] == before["index_watermark"]
        assert after["index_lag"] == 0
        payload = second.store.get_payload(receipt.observation_id, revision=1)
        assert payload["value"] == "durable external fact"
        assert second.runtime is not None
        assert len(
            second.runtime.metering.list_model_calls(subject_id=cfg.subject_id)
        ) == meter_count

    with HeadlessCore(config=cfg, model_handler=handler) as third:
        assert third.status()["world_revision"] == before["world_revision"]
        assert third.runtime is not None
        assert len(
            third.runtime.metering.list_model_calls(subject_id=cfg.subject_id)
        ) == meter_count


def test_headless_single_writer_fails_closed_and_releases_on_stop(tmp_path):
    cfg = config(tmp_path)
    first = HeadlessCore(config=cfg, model_handler=CountingHandler())
    second = HeadlessCore(config=cfg, model_handler=CountingHandler())
    first.start()
    try:
        before = first.status()["world_revision"]
        with pytest.raises(HeadlessWriterBusy):
            second.start()
        assert first.status()["world_revision"] == before
    finally:
        first.stop()

    try:
        second.start()
        assert second.status()["writer_lease_holder"]["pid"] > 0
        assert second.status()["world_revision"] == before
    finally:
        second.stop()


def test_headless_writer_identity_is_canonical_and_non_overridable(tmp_path):
    world = tmp_path / "world.sqlite"
    canonical = HeadlessConfig(world_path=world)
    assert str(canonical.lock_path) == str(world.resolve()) + ".writer.lock"

    with pytest.raises(
        HeadlessConfigurationError,
        match="must equal the canonical World writer lease path",
    ):
        HeadlessConfig(
            world_path=world,
            lock_path=tmp_path / "writer-b.lock",
        )

    explicit_canonical = HeadlessConfig(
        world_path=world,
        lock_path=canonical.lock_path,
    )
    assert explicit_canonical.lock_path == canonical.lock_path


def test_headless_alternate_lock_path_cannot_bypass_live_world_writer(tmp_path):
    world = tmp_path / "world.sqlite"
    cfg_a = HeadlessConfig(world_path=world)
    writer_a = HeadlessCore(config=cfg_a, model_handler=CountingHandler()).start()
    try:
        before = writer_a.status()["world_revision"]
        with pytest.raises(
            HeadlessConfigurationError,
            match="must equal the canonical World writer lease path",
        ):
            HeadlessConfig(
                world_path=world,
                lock_path=tmp_path / "alternate-writer.lock",
            )
        assert writer_a.status()["world_revision"] == before
    finally:
        writer_a.stop()

    writer_b = HeadlessCore(
        config=HeadlessConfig(world_path=world, lock_path=cfg_a.lock_path),
        model_handler=CountingHandler(),
    ).start()
    try:
        assert writer_b.status()["writer_lease_holder"]["pid"] > 0
        assert writer_b.status()["world_revision"] == before
    finally:
        writer_b.stop()


def test_headless_stale_canonical_lock_file_without_os_lease_reopens(tmp_path):
    cfg = config(tmp_path)
    first = HeadlessCore(config=cfg, model_handler=CountingHandler()).start()
    before = first.status()["world_revision"]
    first.stop()

    assert cfg.lock_path is not None
    cfg.lock_path.write_text(
        '{"kind":"stale-corrective-probe","pid":999999,"host":"stale"}\\n',
        encoding="utf-8",
    )

    second = HeadlessCore(config=cfg, model_handler=CountingHandler()).start()
    try:
        assert second.status()["writer_lease_holder"]["pid"] > 0
        assert second.status()["world_revision"] == before
    finally:
        second.stop()


def test_headless_relative_and_absolute_world_share_writer_identity(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    relative = HeadlessConfig(world_path="world.sqlite")
    absolute = HeadlessConfig(world_path=(tmp_path / "world.sqlite").resolve())
    assert relative.world_path == absolute.world_path
    assert relative.lock_path == absolute.lock_path


def test_headless_symlinked_existing_world_shares_writer_identity(tmp_path):
    target = tmp_path / "world.sqlite"
    cfg = HeadlessConfig(world_path=target)
    first = HeadlessCore(config=cfg, model_handler=CountingHandler()).start()
    first.stop()

    link = tmp_path / "world-link.sqlite"
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlink unavailable: {exc}")

    via_link = HeadlessConfig(world_path=link)
    assert via_link.world_path == cfg.world_path
    assert via_link.lock_path == cfg.lock_path


def test_headless_cli_lock_override_is_validation_only(tmp_path):
    world = tmp_path / "world.sqlite"
    rc = headless_cli_main(
        [
            "--world",
            str(world),
            "--lock",
            str(tmp_path / "alternate.lock"),
            "--model-handler",
            "aios_core.headless.testing:deterministic_model_handler",
            "status",
        ]
    )
    assert rc == 2


def test_headless_env_lock_override_is_validation_only(tmp_path, monkeypatch):
    world = tmp_path / "world.sqlite"
    monkeypatch.setenv("AIOS_LOCK_PATH", str(tmp_path / "alternate-env.lock"))
    rc = headless_cli_main(
        [
            "--world",
            str(world),
            "--model-handler",
            "aios_core.headless.testing:deterministic_model_handler",
            "status",
        ]
    )
    assert rc == 2


def test_headless_restart_preserves_fix003_pre_admission_and_requires_authorization(
    tmp_path,
):
    cfg = config(tmp_path)
    handler = CountingHandler("recovered")
    first = HeadlessCore(config=cfg, model_handler=handler).start()
    assert first.runtime is not None
    original_admit = first.runtime.background_model_attempts.admit

    def crash_before_attempt_admission(**_kwargs):
        raise RuntimeError("simulated crash before durable model-attempt admission")

    first.runtime.background_model_attempts.admit = crash_before_attempt_admission
    with pytest.raises(RuntimeError, match="simulated crash"):
        first.submit_user_turn(
            session_id="fix003",
            turn_index=1,
            user_input="same exact input",
            occurred_at=T1,
        )
    assert handler.calls == 0
    first.runtime.background_model_attempts.admit = original_admit
    first.stop()

    second = HeadlessCore(config=cfg, model_handler=handler).start()
    try:
        assert second.runtime is not None
        inspection = second.runtime.inspect_turn_execution(
            session_id="fix003",
            turn_index=1,
            user_input="same exact input",
            occurred_at=T1,
        )
        assert inspection.recovery_disposition == "safe_to_retry"
        assert handler.calls == 0

        with pytest.raises(TurnExecutionInDoubt):
            second.submit_user_turn(
                session_id="fix003",
                turn_index=1,
                user_input="same exact input",
                occurred_at=T1,
            )
        assert handler.calls == 0

        authorized = second.runtime.authorize_turn_retry(
            session_id="fix003",
            turn_index=1,
            user_input="same exact input",
            occurred_at=T1,
            evidence="operator verified provider submission never began",
        )
        assert authorized.retry_authorized is True

        recovered = second.submit_user_turn(
            session_id="fix003",
            turn_index=1,
            user_input="same exact input",
            occurred_at=T1,
        )
        assert recovered.runtime.response == "recovered"
        assert handler.calls == 1
    finally:
        second.stop()


def test_headless_restart_keeps_pending_due_work_and_executes_after_reopen(tmp_path):
    cfg = config(tmp_path)
    handler = CountingHandler("wake-completed")
    first = HeadlessCore(config=cfg, model_handler=handler).start()
    assert first.runtime is not None
    receipt = first.runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.SAFETY,
            rule_id="headless-pending-restart",
            observed_at=T1,
            priority=100,
            dedupe_key="headless-pending-restart",
        )
    )
    assert handler.calls == 0
    first.stop()

    second = HeadlessCore(config=cfg, model_handler=handler).start()
    try:
        due = second.process_due_work(
            now=T2,
            max_wakes=1,
            include_periodic_review=False,
        )
        assert len(due.wakes) == 1
        assert due.wakes[0].wake.wake_id == receipt.wake_id
        assert due.wakes[0].wake.state == "completed"
        assert due.wakes[0].runtime is not None
        assert due.wakes[0].runtime.response == "wake-completed"
        assert handler.calls == 1
    finally:
        second.stop()

    third = HeadlessCore(config=cfg, model_handler=handler).start()
    try:
        due_again = third.process_due_work(
            now=T2 + timedelta(minutes=1),
            max_wakes=1,
            include_periodic_review=False,
        )
        assert due_again.wakes == ()
        assert handler.calls == 1
    finally:
        third.stop()


class AmbiguousHandler:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _snapshot):
        self.calls += 1
        raise RuntimeError("provider transport became ambiguous after dispatch boundary")


def test_headless_restart_preserves_fix002_background_in_doubt_without_reinvoke(
    tmp_path,
):
    cfg = config(tmp_path)
    handler = AmbiguousHandler()
    first = HeadlessCore(config=cfg, model_handler=handler).start()
    assert first.runtime is not None
    receipt = first.runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.SAFETY,
            rule_id="headless-restart-probe",
            observed_at=T1,
            priority=100,
            dedupe_key="headless-restart-probe",
        )
    )
    with pytest.raises(RuntimeError, match="ambiguous"):
        first.runtime.run_wake(
            wake_ref=ObjectRef(object_id=receipt.wake_id, revision=receipt.revision),
            now=T1,
        )
    assert handler.calls == 1
    first.stop()

    second = HeadlessCore(config=cfg, model_handler=handler).start()
    try:
        assert second.runtime is not None
        with pytest.raises(BackgroundModelExecutionInDoubt):
            second.runtime.run_wake(
                wake_ref=ObjectRef(
                    object_id=receipt.wake_id,
                    revision=receipt.revision,
                ),
                now=T2,
            )
        assert handler.calls == 1
    finally:
        second.stop()


class TemporalProbeHandler:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, snapshot):
        self.calls += 1
        if snapshot.round_index == 0:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "future-knowledge-sentinel", "limit": 10},
                        call_id="temporal-probe",
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        assert "future-knowledge-sentinel" not in str(result.data)
        return ModelDirective(response="historical cut preserved")


def test_headless_restart_keeps_fix001_historical_knowledge_cut(tmp_path):
    cfg = config(tmp_path)
    setup_handler = CountingHandler()
    late_spec = SourceAdapterSpec(
        adapter_id="late-import",
        source_kind="late_import",
        dimension="dim:late_import",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    late_record = RealityRecord(
        external_record_id="late-1",
        occurred_at=T0,
        received_at=T2,
        value="future-knowledge-sentinel",
        modality="text",
    )

    first = HeadlessCore(config=cfg, model_handler=setup_handler).start()
    assert first.runtime is not None
    first.ingest_external_fact(adapter=late_spec, record=late_record)
    receipt = first.runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.SAFETY,
            rule_id="historical-background-cut",
            observed_at=T1,
            priority=100,
            dedupe_key="historical-background-cut",
        )
    )
    first.stop()

    probe = TemporalProbeHandler()
    restarted = HeadlessCore(config=cfg, model_handler=probe).start()
    try:
        assert restarted.runtime is not None
        result = restarted.runtime.run_wake(
            wake_ref=ObjectRef(
                object_id=receipt.wake_id,
                revision=receipt.revision,
            ),
            now=T1,
        )
        assert result.runtime is not None
        assert result.runtime.response == "historical cut preserved"
        assert probe.calls == 2
    finally:
        restarted.stop()


# ---------------------------------------------------------------------------
# 分层记忆降级必须可见（宪法对齐审计 2026-10-21 / P0-3）
# ---------------------------------------------------------------------------


def test_missing_summary_handlers_are_announced_not_silent(capsys):
    """总结 handler 缺省时必须显式告警，不允许分层记忆静默空转。

    事故背景：``round_summary_handler`` / ``dimension_summary_handler`` 默认
    为 None，而分层记忆（轮总结 → 日/周/月/季/半年/年 → 3年/5年/10年，见
    ``summaries/scheduler.py`` 的 ``SummaryScale``）完全由它们驱动。缺省时
    Core 安静地不产生任何 SUMMARY：``recent_turns`` 滑出窗口后，模型既看不到
    原始对话、也没有总结可读，长会话连续性直接断档 —— 表现就是「AI 记不住」，
    而使用者无从判断是模型不行还是根本没配。

    Core 允许 None 是架构自由（不绑定具体模型），但生产入口必须把降级说出来。
    """
    from aios_core.headless.cli import _warn_on_missing_summary_handlers

    # 两个都缺：必须同时点名两项
    _warn_on_missing_summary_handlers(None, None)
    err = capsys.readouterr().err
    assert "--round-summary-handler" in err
    assert "--dimension-summary-handler" in err
    assert "分层记忆" in err

    # 只缺维度总结：只点名缺的那一项
    _warn_on_missing_summary_handlers(lambda _req: "x", None)
    err = capsys.readouterr().err
    assert "--dimension-summary-handler" in err
    assert "--round-summary-handler" not in err

    # 都提供：不得有任何噪音
    _warn_on_missing_summary_handlers(lambda _req: "x", lambda _req: "y")
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == ""


def test_due_work_runs_dimension_summaries_when_handler_configured(tmp_path):
    """``due`` 维护周期必须真的驱动维度总结阶梯，而不是只有个空按钮。

    事故背景：``run_due_dimension_summaries`` 存在但零调用方，``process_due_work``
    只串了 wake dispatch + periodic review。结果「日/周/月/季/半年/年」这套
    分层总结永远不跑 —— 这正是 owner 感觉「系统不会自己总结」的直接原因。
    """
    from aios_core.summaries.scheduler import SummaryScheduleResult

    cfg = config(tmp_path)
    core = HeadlessCore(
        config=cfg,
        model_handler=deterministic_model_handler,
        dimension_summary_handler=lambda _req: "dimension summary text",
    ).start()
    try:
        due = core.process_due_work(
            now=T2,
            max_wakes=0,
            include_periodic_review=False,
            include_dimension_summaries=True,
        )
        assert isinstance(due.dimension_summaries, SummaryScheduleResult)
        assert not isinstance(due.dimension_summaries, dict)
    finally:
        core.stop()


def test_due_work_skips_dimension_summaries_gracefully_without_handler(tmp_path):
    """未配置维度总结 handler 时，due 周期必须给出可见的 skip，而不是整体崩溃。

    轻量运行允许不配 handler（Core 的架构自由），但维护周期不能因此抛错，
    否则 wake dispatch / periodic review 也被一起带崩。
    """
    cfg = config(tmp_path)
    core = HeadlessCore(config=cfg, model_handler=deterministic_model_handler).start()
    try:
        due = core.process_due_work(
            now=T2,
            max_wakes=0,
            include_periodic_review=False,
            include_dimension_summaries=True,
        )
        assert isinstance(due.dimension_summaries, dict)
        assert due.dimension_summaries.get("skipped") is True
        assert "dimension_summary_handler" in due.dimension_summaries.get("reason", "")
    finally:
        core.stop()

    # 显式跳过时必须返回 None，而不是 skip 记录。
    core2 = HeadlessCore(config=cfg, model_handler=deterministic_model_handler).start()
    try:
        due2 = core2.process_due_work(
            now=T2,
            max_wakes=0,
            include_periodic_review=False,
            include_dimension_summaries=False,
        )
        assert due2.dimension_summaries is None
    finally:
        core2.stop()


def test_serve_loop_runs_bounded_cycles_and_stops(capsys):
    """``serve`` 就是「点火装置」：必须按 ``--max-cycles`` 跑完并干净停止。"""
    from argparse import Namespace

    from aios_core.headless.cli import _run_serve
    from aios_core.headless.core import DueWorkResult

    class StubCore:
        def __init__(self) -> None:
            self.calls = 0

        def process_due_work(self, **kwargs):
            self.calls += 1
            return DueWorkResult(
                wakes=(),
                periodic_review=None,
                dimension_summaries={"skipped": True, "reason": "stub"},
            )

    stub = StubCore()
    args = Namespace(
        interval=0.0,
        max_cycles=2,
        max_wakes=4,
        skip_periodic_review=False,
        skip_dimension_summaries=False,
        token_budget=None,
    )
    summary = _run_serve(stub, args)
    assert summary["status"] == "serve_stopped"
    assert summary["cycles"] == 2
    assert stub.calls == 2
    assert summary["interrupted"] is False
    lines = [ln for ln in capsys.readouterr().out.strip().splitlines() if ln]
    assert len(lines) == 2
    assert all('"serve_cycle"' in ln for ln in lines)


def test_serve_signal_handlers_turn_sigterm_and_sigint_into_keyboard_interrupt():
    """N-1: serve 循环的信号 handler 必须把 SIGTERM/SIGINT 转成 KeyboardInterrupt。"""
    import signal

    from aios_core.headless.cli import (
        _install_serve_signal_handlers,
        _restore_signal_handlers,
    )

    # pytest 自带 SIGINT handler：恢复后应回到安装前的值，而不是 SIG_DFL。
    before_term = signal.getsignal(signal.SIGTERM)
    before_int = signal.getsignal(signal.SIGINT)
    previous = _install_serve_signal_handlers()
    try:
        for signum in (signal.SIGTERM, signal.SIGINT):
            handler = signal.getsignal(signum)
            with pytest.raises(KeyboardInterrupt):
                handler(signum, None)
    finally:
        _restore_signal_handlers(previous)
    assert signal.getsignal(signal.SIGTERM) == before_term
    assert signal.getsignal(signal.SIGINT) == before_int


def test_serve_loop_stops_gracefully_on_real_sigterm():
    """N-1: 真 SIGTERM 到达 serve 循环时必须走优雅停止路径，不杀死进程。

    不杀进程：信号发给测试进程自身，但循环已装好 handler 把它转成
    KeyboardInterrupt，所以进程存活、循环干净退出、handler 被恢复。
    """
    import signal
    from argparse import Namespace

    from aios_core.headless.cli import _run_serve
    from aios_core.headless.core import DueWorkResult

    class SignallingStubCore:
        def __init__(self) -> None:
            self.calls = 0

        def process_due_work(self, **kwargs):
            self.calls += 1
            signal.raise_signal(signal.SIGTERM)
            return DueWorkResult(
                wakes=(),
                periodic_review=None,
                dimension_summaries={"skipped": True, "reason": "stub"},
            )

    before_term = signal.getsignal(signal.SIGTERM)
    stub = SignallingStubCore()
    args = Namespace(
        interval=0.0,
        max_cycles=0,
        max_wakes=4,
        skip_periodic_review=False,
        skip_dimension_summaries=False,
        token_budget=None,
    )
    summary = _run_serve(stub, args)
    assert summary["status"] == "serve_stopped"
    assert summary["interrupted"] is True
    assert stub.calls == 1
    assert signal.getsignal(signal.SIGTERM) == before_term


def test_emit_flushes_stream_immediately(tmp_path):
    """N-2: _emit 必须立即 flush，否则重定向到文件时输出会被块缓冲扣住。"""
    from aios_core.headless.cli import _emit

    path = tmp_path / "out.jsonl"
    # 8 KiB 缓冲：不 flush 的话这一行会一直留在缓冲区里。
    with open(path, "w", encoding="utf-8", buffering=8192) as stream:
        _emit({"status": "probe"}, stream=stream)
        # 不关写端、另开读端：内容必须已经落盘。
        assert '"probe"' in path.read_text(encoding="utf-8")

def test_headless_source_admission_is_forwarded_to_fused_summary_scheduler(tmp_path):
    def source_admission(_object_id, _object_type, _payload):
        return False

    core = HeadlessCore(
        config=config(tmp_path),
        model_handler=CountingHandler(),
        dimension_summary_handler=lambda _prepared: "summary",
        source_admission=source_admission,
    ).start()
    try:
        assert core.runtime is not None
        scheduler = core.runtime.dimension_summary_scheduler
        assert scheduler is not None
        assert scheduler.service.source_admission is source_admission
    finally:
        core.stop()

def test_headless_discovers_t2_prime_extractor_through_default_live_handler(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    extracted = [{"domain": "self", "statement": "我会先核实证据。"}]

    def provider_extractor(user_input: str, assistant_text: str):
        assert user_input == "普通输入"
        assert assistant_text == "普通回复"
        return extracted

    def provider_handler(_snapshot):
        return None

    provider_handler.extract_durable_facts = provider_extractor  # type: ignore[attr-defined]
    monkeypatch.setattr(live_handler, "_cached", provider_handler)

    with HeadlessCore(
        config=config(tmp_path),
        model_handler=live_handler.handler,
    ) as core:
        assert core.runtime is not None
        assert callable(core.runtime.durable_fact_extractor)
        assert core.runtime.durable_fact_extractor("普通输入", "普通回复") == extracted


def test_headless_discovers_default_dimension_summary_handler_from_model_handler(tmp_path):
    calls = []

    def summarizer(prepared):
        calls.append(prepared)
        return "自动发现的维度总结"

    def handler(_snapshot):
        return ModelDirective(response="ok")

    handler.summarize_dimension = summarizer  # type: ignore[attr-defined]
    core = HeadlessCore(config=config(tmp_path), model_handler=handler).start()
    try:
        assert core.runtime is not None
        scheduler = core.runtime.dimension_summary_scheduler
        assert scheduler is not None
        marker = object()
        assert scheduler.summary_handler(marker) == "自动发现的维度总结"
        assert calls == [marker]
    finally:
        core.stop()


def test_headless_explicit_dimension_summary_handler_overrides_discovered_handler(tmp_path):
    discovered_calls = []
    explicit_calls = []

    def discovered(_prepared):
        discovered_calls.append(True)
        return "discovered"

    def handler(_snapshot):
        return ModelDirective(response="ok")

    handler.summarize_dimension = discovered  # type: ignore[attr-defined]

    def explicit(_prepared):
        explicit_calls.append(True)
        return "explicit"

    core = HeadlessCore(
        config=config(tmp_path),
        model_handler=handler,
        dimension_summary_handler=explicit,
    ).start()
    try:
        assert core.runtime is not None
        scheduler = core.runtime.dimension_summary_scheduler
        assert scheduler is not None
        assert scheduler.summary_handler(object()) == "explicit"
        assert explicit_calls == [True]
        assert discovered_calls == []
    finally:
        core.stop()



def test_headless_external_reality_memory_is_recalled_cleaned_and_stays_excluded_after_restart(
    tmp_path,
):
    """Exercise the production external-fact entry, chat recall, garbage gate and restart."""
    from aios_core.cleaning import GarbageReviewService
    from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService

    cfg = config(tmp_path)
    learned_at = T0 + timedelta(days=1)
    adapter = SourceAdapterSpec(
        adapter_id="headless-orders.synthetic.v1",
        source_kind="order",
        dimension="dim:orders",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="synthetic-order-84721",
        external_revision="1",
        occurred_at=learned_at,
        received_at=learned_at,
        value=(
            "Synthetic order 84721: a blue ceramic desk lamp is scheduled "
            "for delivery on Friday."
        ),
        source_locator="synthetic://orders/84721",
        provenance={"provider": "test-only-headless-adapter"},
    )
    search_query = "synthetic order 84721 blue ceramic desk lamp Friday"
    receipt_holder = {}
    expected = {"source_visible": True}
    observed = []

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": search_query, "limit": 12},
                    ),
                )
            )
        call = snapshot.capability_history[-1]
        assert call.name == "search_world"
        assert call.ok is True
        source_id = receipt_holder["observation_id"]
        matches = [
            item for item in call.data
            if item["object_id"] == source_id and item["revision"] == 1
        ]
        if expected["source_visible"]:
            assert len(matches) == 1
            assert matches[0]["dimension"] == "dim:orders"
            assert "84721" in matches[0]["excerpt"]
            observed.append("visible")
        else:
            assert matches == []
            observed.append("excluded")
        return ModelDirective(
            response=(
                "synthetic external fact recalled"
                if expected["source_visible"]
                else "confirmed garbage remains excluded"
            )
        )

    with HeadlessCore(config=cfg, model_handler=model) as first:
        receipt = first.ingest_external_fact(adapter=adapter, record=record)
        receipt_holder["observation_id"] = receipt.observation_id
        source_ref = ObjectRef(object_id=receipt.observation_id, revision=1)
        assert first.status()["index_lag"] == 0

        recalled = first.submit_user_turn(
            session_id="headless-external-memory-before-cleaning",
            turn_index=1,
            user_input="请查一下合成订单的送达安排。",
            occurred_at=learned_at + timedelta(minutes=2),
        )
        assert recalled.runtime.response == "synthetic external fact recalled"

        assert first.store is not None and first.index is not None
        claim = CognitionWritebackService(
            store=first.store,
            index=first.index,
            subject_id=cfg.subject_id,
        ).commit_claim(
            ClaimWriteRequest(
                content="Synthetic inference: order 84721 has a Friday delivery reminder.",
                evidence_refs=(source_ref,),
                confidence=0.91,
                dimension="dim:orders",
            ),
            learned_at=learned_at + timedelta(minutes=3),
        )
        persisted_claim = first.store.get_payload(claim.claim_id, revision=1)
        assert persisted_claim["subject_id"] == cfg.subject_id
        assert persisted_claim["metadata"]["dimension"] == "dim:orders"

        review = GarbageReviewService(
            store=first.store,
            index=first.index,
            subject_id=cfg.subject_id,
        )
        candidate_ref = review.submit_candidate(
            claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
            record_refs=(source_ref,),
            candidate_reason="synthetic one-off order reminder is not durable memory",
            submitted_at=learned_at + timedelta(minutes=4),
        )
        confirmed = review.review_candidate_with_model(
            candidate_ref=candidate_ref,
            reviewer=lambda _candidate: {
                "decision": "confirm",
                "reason": "synthetic independent review confirms transient order noise",
            },
            reviewed_at=learned_at + timedelta(minutes=5),
            reviewer_id="test-only-independent-reviewer",
        )
        assert confirmed.review_state.value == "confirmed"
        assert first.store.get_payload(claim.claim_id)["status"] == "retracted"
        # Cleaning retracts the derived Claim; the canonical external Observation remains.
        assert first.store.get_payload(receipt.observation_id, revision=1)["value"] == record.value

        expected["source_visible"] = False
        cleaned = first.submit_user_turn(
            session_id="headless-external-memory-after-cleaning",
            turn_index=1,
            user_input="再次核实合成订单的历史记忆。",
            occurred_at=learned_at + timedelta(minutes=6),
        )
        assert cleaned.runtime.response == "confirmed garbage remains excluded"

    # A fresh HeadlessCore process rebuilds the search projection and the durable
    # garbage-admission audit; a new chat must still fail closed on that source.
    with HeadlessCore(config=cfg, model_handler=model) as restarted:
        assert restarted.status()["index_lag"] == 0
        assert restarted.store is not None
        preserved = restarted.store.get_payload(receipt_holder["observation_id"], revision=1)
        assert preserved["value"] == record.value
        after_restart = restarted.submit_user_turn(
            session_id="headless-external-memory-after-restart",
            turn_index=1,
            user_input="重启后再次核实合成订单的历史记忆。",
            occurred_at=learned_at + timedelta(minutes=8),
        )
        assert after_restart.runtime.response == "confirmed garbage remains excluded"

    assert observed == ["visible", "excluded", "excluded"]
