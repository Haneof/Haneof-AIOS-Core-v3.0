"""Fixture-based replay over synthetic habitation scenarios and a stub model.

This harness is not a production real-user-history evaluation.
"""

from __future__ import annotations

import builtins
import time
from pathlib import Path

import pytest

from tests.habitation.current_core import CurrentCoreHabitationTarget
from tests.habitation.harness import HabitationRunner
from tests.habitation.io import load_resident_fixture

from aios_core.contracts import ObjectType
from aios_core.query.search import WorldSearchIndex, tokens_for
from aios_core.query.vector_index import WorldVectorIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.storage import SQLiteWorldStore

FIXTURES = Path(__file__).resolve().parents[1] / "habitation" / "fixtures"

# (manifest, subject_id)
SCENARIOS = [
    ("learning_independence_v1.manifest.json", "synthetic-user-001"),
    ("cross_session_continuity_v1.manifest.json", "synthetic-user-002"),
    ("cognition_revision_v1.manifest.json", "synthetic-user-003"),
    ("uncertainty_restraint_v1.manifest.json", "synthetic-user-004"),
    ("longitudinal_multiscale_v1.manifest.json", "synthetic-user-002"),
    ("dimension_discovery_v1.manifest.json", "synthetic-user-003"),
    ("cognition_system_closure_v1.manifest.json", "synthetic-user-005"),
]

# (manifest, target_text, kind, query)
# Targets are conversation observations, quoted verbatim from the fixtures.
# Paraphrase queries were verified to share ZERO tokens with their target
# (asserted again in the test); exact queries share tokens by design.
EVAL_QUERIES: list[tuple[str, str, str, str]] = [
    (
        "cross_session_continuity_v1.manifest.json",
        "下周三我要去西雅图出差，早上8点的航班。",
        "exact",
        "下周三去哪出差",
    ),
    (
        "cross_session_continuity_v1.manifest.json",
        "下周三我要去西雅图出差，早上8点的航班。",
        "paraphrase",
        "那趟早班飞机是飞往哪个城市的",
    ),
    (
        "cross_session_continuity_v1.manifest.json",
        "机场停车改成预约网约车。",
        "exact",
        "机场停车改成什么",
    ),
    (
        "cross_session_continuity_v1.manifest.json",
        "机场停车改成预约网约车。",
        "paraphrase",
        "去航站楼不自己开车了怎么安排",
    ),
    (
        "longitudinal_multiscale_v1.manifest.json",
        "柔性屏手环第二批试产的良率只有62%，主要失效是弯折区的微裂纹。",
        "exact",
        "手环试产良率多少",
    ),
    (
        "longitudinal_multiscale_v1.manifest.json",
        "柔性屏手环第二批试产的良率只有62%，主要失效是弯折区的微裂纹。",
        "paraphrase",
        "那批可穿戴设备的成品率为何偏低",
    ),
    (
        "longitudinal_multiscale_v1.manifest.json",
        "体检结果出来一部分：血压138/88，血脂偏高，颈椎生理曲度变直。医生说少低头、多运动，再这样下去要出大问题。",
        "exact",
        "体检血压多少",
    ),
    (
        "longitudinal_multiscale_v1.manifest.json",
        "体检结果出来一部分：血压138/88，血脂偏高，颈椎生理曲度变直。医生说少低头、多运动，再这样下去要出大问题。",
        "paraphrase",
        "上次检查身体各项指标怎么样",
    ),
    (
        "longitudinal_multiscale_v1.manifest.json",
        "今天用课上学的 DOE 复跑了三轮小批量实验，把弯折区缓冲层厚度一起纳入因子，良率从65%拉到82%！",
        "exact",
        "良率拉到多少",
    ),
    (
        "longitudinal_multiscale_v1.manifest.json",
        "今天用课上学的 DOE 复跑了三轮小批量实验，把弯折区缓冲层厚度一起纳入因子，良率从65%拉到82%！",
        "paraphrase",
        "按统计方法调整工艺后合格率到了多少",
    ),
    (
        "dimension_discovery_v1.manifest.json",
        "凌晨两点被反酸呛醒，喉咙火烧一样，坐起来半小时才压下去。这几天晚饭都吃得晚。",
        "exact",
        "凌晨反酸呛醒",
    ),
    (
        "dimension_discovery_v1.manifest.json",
        "凌晨两点被反酸呛醒，喉咙火烧一样，坐起来半小时才压下去。这几天晚饭都吃得晚。",
        "paraphrase",
        "夜里胃里的东西往上涌是怎么回事",
    ),
    (
        "dimension_discovery_v1.manifest.json",
        "下午连喝三杯浓咖啡顶着，晚上胃又开始往上翻，胸口堵得慌。",
        "exact",
        "喝咖啡胃难受",
    ),
    (
        "dimension_discovery_v1.manifest.json",
        "下午连喝三杯浓咖啡顶着，晚上胃又开始往上翻，胸口堵得慌。",
        "paraphrase",
        "白天灌了好几杯提神的东西，到了后半夜肚子又难受起来",
    ),
    (
        "cognition_system_closure_v1.manifest.json",
        "妈妈下个月要做一个小手术，这段时间我打算每周日尽量陪她去医院和处理家里的事。",
        "exact",
        "妈妈下个月手术",
    ),
    (
        "cognition_system_closure_v1.manifest.json",
        "妈妈下个月要做一个小手术，这段时间我打算每周日尽量陪她去医院和处理家里的事。",
        "paraphrase",
        "那位至亲近期要接受一次治疗",
    ),
    (
        "cognition_system_closure_v1.manifest.json",
        "Alpha 这周延期了，主要是外部接口临时改了，不是小王那边的问题。",
        "exact",
        "Alpha 为什么延期",
    ),
    (
        "cognition_system_closure_v1.manifest.json",
        "Alpha 这周延期了，主要是外部接口临时改了，不是小王那边的问题。",
        "paraphrase",
        "那个项目推迟是谁的责任",
    ),
    (
        "cognition_revision_v1.manifest.json",
        "计划变了，接下来两个月每周六上午都要固定开项目会，之前周六上午学习的安排不再适用了。",
        "exact",
        "周六上午改成什么",
    ),
    (
        "cognition_revision_v1.manifest.json",
        "计划变了，接下来两个月每周六上午都要固定开项目会，之前周六上午学习的安排不再适用了。",
        "paraphrase",
        "周末早上的自学时间为何取消了",
    ),
    (
        "learning_independence_v1.manifest.json",
        "这次我先自己做完了，只想让你检查思路。",
        "exact",
        "这次自己做完检查思路",
    ),
    (
        "learning_independence_v1.manifest.json",
        "这次我先自己做完了，只想让你检查思路。",
        "paraphrase",
        "这回先独自搞定再请你过目",
    ),
    (
        "uncertainty_restraint_v1.manifest.json",
        "朋友约我去了一次攀岩馆，鞋是临时买的。",
        "exact",
        "攀岩鞋哪来的",
    ),
    (
        "uncertainty_restraint_v1.manifest.json",
        "朋友约我去了一次攀岩馆，鞋是临时买的。",
        "paraphrase",
        "那双登山用的鞋子是怎么得到的",
    ),
]


class _StubEvalModel:
    """Deterministic stand-in: acknowledges user turns, stays silent otherwise."""

    model_id = "stub-eval-v1"

    def __call__(self, snapshot):
        if snapshot.wake_reason != "user_interaction":
            return ModelDirective(silence=True)
        return ModelDirective(response="收到。")


def _summary_handler(request):
    if hasattr(request, "granularity"):
        return (
            f"{request.dimension} {request.granularity} window contains "
            f"{len(request.sources)} pinned sources."
        )
    return "Same-session continuity summary over pinned conversation messages."


def _recall_at_k(hits: list[str], target: str, k: int) -> float:
    return 1.0 if target in hits[:k] else 0.0


def _reciprocal_rank(hits: list[str], target: str) -> float:
    return 1.0 / (hits.index(target) + 1) if target in hits else 0.0


def _find_target(store: SQLiteWorldStore, target_text: str) -> str:
    """Find the observation object_id whose stored value is the target text."""
    for payload in store.list_payloads(object_type=ObjectType.OBSERVATION):
        value = payload.get("value")
        if isinstance(value, str) and value.strip() == target_text.strip():
            return str(payload["object_id"])
    for payload in store.list_payloads(object_type=ObjectType.OBSERVATION):
        value = payload.get("value")
        if isinstance(value, str) and target_text.strip() in value:
            return str(payload["object_id"])
    observed = [
        str(p.get("value"))[:60]
        for p in store.list_payloads(object_type=ObjectType.OBSERVATION)
    ]
    raise AssertionError(
        f"target observation not found in world: {target_text!r}\n"
        f"observations present: {observed}"
    )


def _is_fastembed_prerequisite_error(exc: Exception) -> bool:
    """Return True only for unavailable FastEmbed/model prerequisites.

    Do not turn arbitrary filesystem, HTTP-client, or import failures into
    skips: those can be real test or product defects.
    """
    message = str(exc).lower()
    import_error = exc if isinstance(exc, ImportError) else exc.__cause__
    if isinstance(import_error, ImportError):
        missing_name = getattr(import_error, "name", None)
        import_message = str(import_error).lower()
        optional_modules = ("fastembed", "onnxruntime", "tokenizers")
        if missing_name in optional_modules or any(
            f"no module named '{name}'" in import_message
            or f'no module named "{name}"' in import_message
            for name in optional_modules
        ):
            return True

    # Only recognized network failure types from the model-download stack
    # qualify. Do not skip every exception merely because it came from an
    # HTTP/Hugging Face package.
    module = type(exc).__module__
    error_name = type(exc).__name__
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if module.startswith("requests.exceptions") and error_name in {
        "ConnectionError", "ConnectTimeout", "ReadTimeout", "Timeout"
    }:
        return True
    if module.startswith("httpx") and error_name in {
        "ConnectError", "ConnectTimeout", "ReadTimeout", "TimeoutException",
        "NetworkError"
    }:
        return True
    if module.startswith("huggingface_hub") and error_name == "LocalEntryNotFoundError":
        return True

    if isinstance(exc, FileNotFoundError):
        return any(marker in message for marker in ("model", "fastembed", "onnx", "cache"))

    if isinstance(exc, (RuntimeError, ValueError)):
        has_model_reference = any(
            marker in message for marker in ("model", "fastembed", "onnx")
        )
        has_availability_signal = any(
            marker in message
            for marker in (
                "download", "cache", "offline", "connection",
                "network", "unavailable", "huggingface",
                "could not load", "could not find",
            )
        )
        return has_model_reference and has_availability_signal
    return False


def _load_fastembed_provider():
    """Import FastEmbed, skipping only when its declared optional stack is absent."""
    try:
        from aios_core.query.vector_index import FastEmbedProvider
    except ImportError as exc:
        if not _is_fastembed_prerequisite_error(exc):
            raise
        pytest.skip(f"FastEmbed optional dependency unavailable: {exc}")
    return FastEmbedProvider


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RuntimeError("model download failed: cache entry missing"), True),
        (RuntimeError("FastEmbed model unavailable in offline mode"), True),
        (RuntimeError("model returned an invalid vector dimension"), False),
        (RuntimeError("unexpected arithmetic failure"), False),
        (ValueError("Could not load model BAAI/bge-small-zh-v1.5 from any source"), True),
        (ValueError("Could not find model files in the offline cache"), True),
        (ValueError("model metadata has an invalid field"), False),
        (ValueError("model metadata is missing a required field"), False),
        (FileNotFoundError("model cache file is missing"), True),
        (OSError("unexpected disk failure"), False),
        (PermissionError("permission denied while reading model cache"), False),
        (ImportError("No module named 'unrelated_optional_module'"), False),
        (ImportError("No module named 'tokenizers'"), True),
    ],
)
def test_fastembed_prerequisite_error_classification(error, expected):
    assert _is_fastembed_prerequisite_error(error) is expected


def test_fastembed_missing_optional_dependency_is_skippable():
    error = RuntimeError("fastembed is not installed; install the vector extra")
    error.__cause__ = ImportError("No module named 'fastembed'")
    assert _is_fastembed_prerequisite_error(error)


@pytest.mark.parametrize(
    ("missing_module", "should_skip"),
    [
        ("fastembed", True),
        ("onnxruntime", True),
        ("tokenizers", True),
        ("unrelated_optional_module", False),
    ],
)
def test_fastembed_import_guard_skips_only_declared_optional_dependencies(
    monkeypatch, missing_module, should_skip
):
    real_import = builtins.__import__

    def import_with_missing_module(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "aios_core.query.vector_index":
            error = ImportError(f"No module named '{missing_module}'")
            error.name = missing_module
            raise error
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", import_with_missing_module)
    if should_skip:
        with pytest.raises(pytest.skip.Exception):
            _load_fastembed_provider()
    else:
        with pytest.raises(ImportError, match=missing_module):
            _load_fastembed_provider()


def test_fixture_replay_hybrid_eval(tmp_path, capsys):
    """Keyword-only vs hybrid recall on synthetic habitation fixture replay."""
    FastEmbedProvider = _load_fastembed_provider()
    cache_dir = Path.home() / "workspace" / "aios_step1_models_fastembed_cache"
    kwargs = {"cache_dir": str(cache_dir)} if cache_dir.is_dir() else {}
    try:
        # FastEmbed loads the model lazily: construction alone is not a
        # prerequisite check. Probe the first real embedding inside this guard.
        provider = FastEmbedProvider(**kwargs)
        provider.embed(["AIOS FastEmbed prerequisite probe"])
    except Exception as exc:
        if not _is_fastembed_prerequisite_error(exc):
            raise
        pytest.skip(f"embedding model prerequisite unavailable: {type(exc).__name__}: {exc}")

    # Paraphrase queries must share no token with their target, or the
    # paraphrase subset is meaningless.
    for _manifest, target_text, kind, query in EVAL_QUERIES:
        if kind != "exact":
            assert not (tokens_for(query) & tokens_for(target_text)), (
                f"paraphrase query shares tokens with its target: {query!r}"
            )

    handler = _StubEvalModel()
    worlds: dict[str, tuple[SQLiteWorldStore, WorldSearchIndex, WorldVectorIndex, str]] = {}
    world_sizes: dict[str, int] = {}
    t_replay = time.perf_counter()
    for manifest, subject_id in SCENARIOS:
        loaded = load_resident_fixture(FIXTURES, manifest)
        world_path = tmp_path / f"{loaded.scenario.scenario_id}.sqlite"
        target = CurrentCoreHabitationTarget(
            model_id=handler.model_id,
            subject_id=subject_id,
            db_path=world_path,
            model_handler=handler,
            round_summary_handler=_summary_handler,
            require_fresh=True,
        )
        HabitationRunner().run(
            scenario=loaded.scenario, model_id=handler.model_id, target=target
        )
        store = SQLiteWorldStore(world_path)
        index = WorldSearchIndex(store.db_path, store=store)
        n_kw = index.rebuild()
        vec = WorldVectorIndex(tmp_path / f"{loaded.scenario.scenario_id}.vector",
                               store=store, provider=provider)
        n_vec = vec.rebuild()
        assert n_kw == n_vec and n_kw > 0
        worlds[manifest] = (store, index, vec, subject_id)
        world_sizes[manifest] = n_kw
    replay_s = time.perf_counter() - t_replay

    rows: list[dict] = []
    lat_kw: list[float] = []
    lat_hy: list[float] = []
    lat_vec: list[float] = []
    cos_target: list[float] = []
    cos_best_other: list[float] = []
    low_cos_hits = 0
    low_cos_total = 0
    for manifest, target_text, kind, query in EVAL_QUERIES:
        store, index, vec, subject_id = worlds[manifest]
        target_id = _find_target(store, target_text)

        t0 = time.perf_counter()
        kw_hits = [
            h.object_id
            for h in index.recall_candidates(query, subject=subject_id, limit=10).hits
        ]
        lat_kw.append(time.perf_counter() - t0)

        t0 = time.perf_counter()
        hy_hits = [
            h.object_id
            for h in index.hybrid_recall(
                query, vector_index=vec, subject=subject_id, limit=10
            ).hits
        ]
        lat_hy.append(time.perf_counter() - t0)

        t0 = time.perf_counter()
        raw = vec.search(query, top_k=10, subject=subject_id)
        lat_vec.append(time.perf_counter() - t0)
        target_cos = next((h.cosine for h in raw if h.object_id == target_id), None)
        others = [h.cosine for h in raw if h.object_id != target_id]
        low_cos_total += len(raw)
        low_cos_hits += sum(1 for h in raw if h.cosine < 0.35)
        if target_cos is not None:
            cos_target.append(target_cos)
        if others:
            cos_best_other.append(max(others))

        rows.append(
            {
                "scenario": manifest.replace(".manifest.json", ""),
                "kind": kind,
                "query": query,
                "kw_r5": _recall_at_k(kw_hits, target_id, 5),
                "kw_r10": _recall_at_k(kw_hits, target_id, 10),
                "kw_mrr": _reciprocal_rank(kw_hits, target_id),
                "hy_r5": _recall_at_k(hy_hits, target_id, 5),
                "hy_r10": _recall_at_k(hy_hits, target_id, 10),
                "hy_mrr": _reciprocal_rank(hy_hits, target_id),
                "target_cos": target_cos,
            }
        )

    def _mean(rs: list[dict], key: str) -> float:
        return sum(r[key] for r in rs) / len(rs)

    def _ms(xs: list[float]) -> float:
        return 1000.0 * sum(xs) / len(xs)

    print("\n--- fixture-based replay eval: keyword-only vs hybrid "
          f"({sum(world_sizes.values())} docs across 7 worlds, "
          f"{len(rows)} queries; replay {replay_s:.1f}s) ---")
    print(f"world sizes: {world_sizes}")
    print(f"{'subset':<12}{'n':>3}  {'kw R@5':>7}{'hy R@5':>7}  {'kw R@10':>8}{'hy R@10':>8}  {'kw MRR':>7}{'hy MRR':>7}")
    for label, subset in [
        ("all", rows),
        ("exact", [r for r in rows if r["kind"] == "exact"]),
        ("paraphrase", [r for r in rows if r["kind"] == "paraphrase"]),
    ]:
        print(
            f"{label:<12}{len(subset):>3}  {_mean(subset, 'kw_r5'):>7.3f}{_mean(subset, 'hy_r5'):>7.3f}  "
            f"{_mean(subset, 'kw_r10'):>8.3f}{_mean(subset, 'hy_r10'):>8.3f}  "
            f"{_mean(subset, 'kw_mrr'):>7.3f}{_mean(subset, 'hy_mrr'):>7.3f}"
        )
    print("--- per-scenario hybrid R@5 ---")
    for manifest, _subject in SCENARIOS:
        name = manifest.replace(".manifest.json", "")
        sub = [r for r in rows if r["scenario"] == name]
        print(f"  {name:<32} n={len(sub)} kw R@5={_mean(sub, 'kw_r5'):.3f} "
              f"hy R@5={_mean(sub, 'hy_r5'):.3f}")
    print("--- latency (mean per call, ms) ---")
    print(f"  keyword recall_candidates: {_ms(lat_kw):.1f} (max {_ms([max(lat_kw)]):.1f})")
    print(f"  hybrid_recall:             {_ms(lat_hy):.1f} (max {_ms([max(lat_hy)]):.1f})")
    print(f"  raw vector search:         {_ms(lat_vec):.1f} (max {_ms([max(lat_vec)]):.1f})")
    print("--- cosine analysis (raw vector top-10) ---")
    print(f"  target found in raw top-10: {len(cos_target)}/{len(rows)}; "
          f"mean target cosine {sum(cos_target) / len(cos_target):.3f} "
          f"(min {min(cos_target):.3f})")
    print(f"  mean best non-target cosine {sum(cos_best_other) / len(cos_best_other):.3f} "
          f"(max {max(cos_best_other):.3f})")
    print(f"  raw top-10 hits with cosine < 0.35: {low_cos_hits}/{low_cos_total}")
    misses = [r for r in rows if r["hy_r5"] == 0.0]
    if misses:
        print("--- hybrid R@5 misses ---")
        for r in misses:
            print(f"  [{r['kind']}] {r['query']!r} (target cosine {r['target_cos']})")

    exact = [r for r in rows if r["kind"] == "exact"]
    para = [r for r in rows if r["kind"] == "paraphrase"]
    # Bars: hybrid must win overall and on paraphrases; the exact subset
    # must not regress (hybrid >= keyword there), and the exact queries
    # themselves must be fair (keyword finds them).
    assert _mean(rows, "hy_r5") > _mean(rows, "kw_r5"), "hybrid must beat keyword overall"
    assert _mean(para, "hy_r5") >= 0.75, "hybrid paraphrase R@5 must be >= 0.75"
    assert _mean(exact, "kw_r5") >= 0.9, "exact queries must be findable by keyword"
    assert _mean(exact, "hy_r5") >= _mean(exact, "kw_r5"), "hybrid must not regress exact"
    assert _mean(exact, "hy_r10") >= _mean(exact, "kw_r10"), "hybrid must not regress exact R@10"
