"""Step 1 hybrid recall: keyword + semantic vector index (RRF fusion).

Unit tests use a deterministic stub embedding provider (no model
download, no network). The offline evaluation at the bottom uses the
real fastembed provider and is skipped when the model is unavailable.

Acceptance (from the optimisation plan, step 1):
  * hybrid recall beats keyword-only overall (Recall@K, MRR);
  * hybrid wins the paraphrase/synonym subset (zero token overlap);
  * the keyword path does not regress on the exact-keyword subset.
"""

from __future__ import annotations

import builtins
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import pytest

from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    SourceClass,
    TemporalExtent,
    new_object_id,
)
from aios_core.query.search import WorldSearchIndex, tokens_for
from aios_core.query.vector_index import WorldVectorIndex
from aios_core.storage import SQLiteWorldStore

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Stub provider: deterministic 4-dim vectors, no model, no network.
# ---------------------------------------------------------------------------


class StubProvider:
    """Maps exact texts to fixed unit vectors; anything else -> [0,0,0,1]."""

    model_id = "stub/test-v1"
    dim = 4

    def __init__(self, vec_map: dict[str, list[float]] | None = None) -> None:
        self.vec_map = vec_map or {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(self.vec_map.get(t, [0.0, 0.0, 0.0, 1.0])) for t in texts]


class BrokenProvider:
    model_id = "stub/broken-v1"
    dim = 4

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("model unavailable (test)")


def _commit_observation(
    store: SQLiteWorldStore, text: str, *, subject_id: str = "resident-1"
) -> str:
    object_id = new_object_id(ObjectType.OBSERVATION)
    store.commit(
        [
            Observation(
                object_id=object_id,
                subject_id=subject_id,
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="hybrid.recall.test",
                source_kind="conversation",
                modality="text",
                value=text,
            )
        ],
        OperationRequest(
            operation_name="hybrid.recall.test.ingest",
            expected_world_revision=store.current_world_revision(),
            reason="step 1 hybrid recall test fixture",
            idempotency_key=f"hybrid-test-{object_id}",
            source_class=SourceClass.PLATFORM,
        ),
    )
    return object_id


def _build(tmp_path, texts: list[str]):
    """Store + keyword index + vector index over the given texts."""
    store = SQLiteWorldStore(tmp_path / "world.db")
    ids = [_commit_observation(store, text) for text in texts]
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() == len(texts)
    return store, index, ids


def _vector_index(tmp_path, store, provider) -> WorldVectorIndex:
    vec = WorldVectorIndex(tmp_path / "vectors.db", store=store, provider=provider)
    assert vec.rebuild() > 0
    return vec

def test_subject_filter_precedes_vector_top_k(tmp_path):
    """Foreign-subject near-neighbours must not starve the requested subject."""
    store = SQLiteWorldStore(tmp_path / "world.db")
    foreign_texts = [f"foreign document {number}" for number in range(60)]
    for text in foreign_texts:
        _commit_observation(store, text, subject_id="resident-2")
    target_text = "semantic memory item"
    target_id = _commit_observation(store, target_text, subject_id="resident-1")
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() == len(foreign_texts) + 1

    vectors = {text: [1.0, 0.0, 0.0, 0.0] for text in foreign_texts}
    vectors[target_text] = [0.8, 0.6, 0.0, 0.0]
    query = "unrelated retrieval prompt"
    vectors[query] = [1.0, 0.0, 0.0, 0.0]
    vector_index = _vector_index(tmp_path, store, StubProvider(vectors))

    # The global Top-K is crowded by 60 higher-scoring foreign rows.
    assert target_id not in {
        hit.object_id for hit in vector_index.search(query, top_k=50)
    }

    scoped = vector_index.search(query, top_k=10, subject="resident-1")
    assert target_id in {hit.object_id for hit in scoped}
    assert all(hit.object_id == target_id for hit in scoped)

    hybrid = index.hybrid_recall(
        query,
        vector_index=vector_index,
        subject="resident-1",
        limit=10,
    )
    assert target_id in {hit.object_id for hit in hybrid.hits}
    assert all(hit.subject_id == "resident-1" for hit in hybrid.hits)




def test_subject_scoped_search_rebuilds_legacy_vector_sidecar(tmp_path):
    """Legacy sidecars without subject_id are rebuilt before scoped search."""
    target_text = "current resident memory"
    store, _index, ids = _build(tmp_path, [target_text])
    vector_path = tmp_path / "legacy-vectors.db"

    # Simulate a prior-release sidecar with a completed watermark but no
    # subject_id column. The stale row must be discarded during migration.
    conn = sqlite3.connect(vector_path)
    try:
        conn.executescript(
            """
            CREATE TABLE vector_docs(
                object_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                model_id TEXT NOT NULL,
                dim INTEGER NOT NULL,
                vector BLOB NOT NULL,
                text_sha256 TEXT NOT NULL,
                PRIMARY KEY(object_id, revision)
            );
            CREATE TABLE vector_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )
        conn.executemany(
            "INSERT INTO vector_meta(key, value) VALUES(?, ?)",
            [
                ("vector_watermark_world_revision", str(store.current_world_revision())),
                ("vector_model_id", "stub/test-v1"),
                ("vector_dim", "4"),
            ],
        )
        conn.execute(
            "INSERT INTO vector_docs VALUES(?,?,?,?,?,?)",
            (
                "legacy-stale-object",
                1,
                "stub/test-v1",
                4,
                sqlite3.Binary(b"\\x00" * 16),
                "legacy",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    provider = StubProvider(
        {
            target_text: [1.0, 0.0, 0.0, 0.0],
            "legacy migration query": [1.0, 0.0, 0.0, 0.0],
        }
    )
    vector_index = WorldVectorIndex(vector_path, store=store, provider=provider)
    hits = vector_index.search(
        "legacy migration query", top_k=5, subject="resident-1"
    )

    assert ids[0] in {hit.object_id for hit in hits}
    assert "legacy-stale-object" not in {hit.object_id for hit in hits}
    with sqlite3.connect(vector_path) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(vector_docs)")
        }
    assert "subject_id" in columns


# ---------------------------------------------------------------------------
# Fallback behaviour
# ---------------------------------------------------------------------------


def test_hybrid_without_vector_index_is_identical_to_keyword(tmp_path):
    texts = [
        "弟弟的生日是五月三号",
        "妈妈喜欢吃辣的川菜",
        "下周三去上海出差",
    ]
    _store, index, ids = _build(tmp_path, texts)

    kw = index.recall_candidates("弟弟过生日", subject="resident-1", limit=10)
    hy = index.hybrid_recall("弟弟过生日", subject="resident-1", limit=10)

    assert [(h.object_id, h.revision, h.score) for h in hy.hits] == [
        (h.object_id, h.revision, h.score) for h in kw.hits
    ]
    assert all(h.retrieval_source == "keyword" for h in hy.hits)
    assert hy.hits[0].object_id == ids[0]


def test_hybrid_falls_back_to_keyword_when_vector_index_fails(tmp_path):
    texts = [
        "弟弟的生日是五月三号",
        "妈妈喜欢吃辣的川菜",
        "下周三去上海出差",
    ]
    _store, index, ids = _build(tmp_path, texts)
    # No rebuild: the broken provider raises on the first embed inside
    # hybrid_recall's catch_up, which must degrade to keyword-only.
    vec = WorldVectorIndex(tmp_path / "vectors.db", store=_store, provider=BrokenProvider())

    kw = index.recall_candidates("弟弟过生日", subject="resident-1", limit=10)
    hy = index.hybrid_recall(
        "弟弟过生日", vector_index=vec, subject="resident-1", limit=10
    )

    assert [(h.object_id, h.revision, h.score) for h in hy.hits] == [
        (h.object_id, h.revision, h.score) for h in kw.hits
    ]
    assert all(h.retrieval_source == "keyword" for h in hy.hits)


def test_hybrid_falls_back_to_keyword_for_historical_view(tmp_path):
    texts = ["弟弟的生日是五月三号", "妈妈喜欢吃辣的川菜"]
    _store, index, _ids = _build(tmp_path, texts)
    vec = _vector_index(
        tmp_path,
        _store,
        StubProvider({"弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0]}),
    )

    kw = index.recall_candidates(
        "弟弟过生日", subject="resident-1", as_of=NOW, limit=10
    )
    hy = index.hybrid_recall(
        "弟弟过生日", vector_index=vec, subject="resident-1", as_of=NOW, limit=10
    )

    assert [(h.object_id, h.revision, h.score) for h in hy.hits] == [
        (h.object_id, h.revision, h.score) for h in kw.hits
    ]


# ---------------------------------------------------------------------------
# Fusion ordering with the stub provider
# ---------------------------------------------------------------------------


def test_hybrid_finds_vector_only_hit(tmp_path):
    """Query with zero token overlap: keyword finds nothing, vector finds it."""
    texts = [
        "弟弟的生日是五月三号",
        "妈妈喜欢吃辣的川菜",
        "下周三去上海出差",
    ]
    _store, index, ids = _build(tmp_path, texts)
    vec = _vector_index(
        tmp_path,
        _store,
        StubProvider(
            {
                "弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0],
                "妈妈喜欢吃辣的川菜": [0.0, 1.0, 0.0, 0.0],
                "下周三去上海出差": [0.0, 0.0, 1.0, 0.0],
                "家里老幺的周年纪念日": [1.0, 0.0, 0.0, 0.0],
            }
        ),
    )

    query = "家里老幺的周年纪念日"
    # Construction check: the query shares no token with the target text.
    assert not (tokens_for(query) & tokens_for(texts[0]))

    kw = index.recall_candidates(query, subject="resident-1", limit=10)
    assert ids[0] not in {h.object_id for h in kw.hits}

    hy = index.hybrid_recall(query, vector_index=vec, subject="resident-1", limit=10)
    assert hy.hits[0].object_id == ids[0]
    assert hy.hits[0].retrieval_source == "vector"


def test_hybrid_marks_both_channel_hit_and_orders_fusion(tmp_path):
    texts = [
        "弟弟的生日是五月三号",
        "妈妈喜欢吃辣的川菜",
        "下周三去上海出差",
    ]
    _store, index, ids = _build(tmp_path, texts)

    # Vector ranks C first, keyword ranks A first; both channels agree on A
    # only when the query vector points at A.
    vec = _vector_index(
        tmp_path,
        _store,
        StubProvider(
            {
                "弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0],
                "妈妈喜欢吃辣的川菜": [0.0, 1.0, 0.0, 0.0],
                "下周三去上海出差": [0.0, 0.0, 1.0, 0.0],
                "弟弟过生日": [1.0, 0.0, 0.0, 0.0],
            }
        ),
    )
    hy = index.hybrid_recall("弟弟过生日", vector_index=vec, subject="resident-1", limit=10)
    assert hy.hits[0].object_id == ids[0]
    assert hy.hits[0].retrieval_source == "hybrid"

    # Same query, vector pointing at C: A is keyword-only, C is vector-only;
    # equal RRF scores tie-break by keyword score, so A stays first.
    vec2 = WorldVectorIndex(
        tmp_path / "vectors2.db",
        store=_store,
        provider=StubProvider(
            {
                "弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0],
                "妈妈喜欢吃辣的川菜": [0.0, 1.0, 0.0, 0.0],
                "下周三去上海出差": [0.0, 0.0, 1.0, 0.0],
                "弟弟过生日": [0.0, 0.0, 1.0, 0.0],
            }
        ),
    )
    assert vec2.rebuild() == 3
    hy2 = index.hybrid_recall(
        "弟弟过生日", vector_index=vec2, subject="resident-1", limit=10
    )
    order = [h.object_id for h in hy2.hits]
    sources = {h.object_id: h.retrieval_source for h in hy2.hits}
    assert order[0] == ids[0]
    assert sources[ids[0]] == "keyword"
    assert ids[2] in order
    assert sources[ids[2]] == "vector"


# ---------------------------------------------------------------------------
# Rebuildability and tombstones
# ---------------------------------------------------------------------------


def test_vector_rebuild_reproduces_identical_results(tmp_path):
    texts = ["弟弟的生日是五月三号", "妈妈喜欢吃辣的川菜", "下周三去上海出差"]
    _store, index, ids = _build(tmp_path, texts)
    provider = StubProvider(
        {
            "弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0],
            "妈妈喜欢吃辣的川菜": [0.0, 1.0, 0.0, 0.0],
            "下周三去上海出差": [0.0, 0.0, 1.0, 0.0],
            "家里老幺的周年纪念日": [1.0, 0.0, 0.0, 0.0],
        }
    )
    vec = _vector_index(tmp_path, _store, provider)

    before = index.hybrid_recall(
        "家里老幺的周年纪念日", vector_index=vec, subject="resident-1", limit=10
    )
    assert vec.rebuild() == 3
    after = index.hybrid_recall(
        "家里老幺的周年纪念日", vector_index=vec, subject="resident-1", limit=10
    )
    assert [(h.object_id, h.revision, h.score) for h in after.hits] == [
        (h.object_id, h.revision, h.score) for h in before.hits
    ]
    assert after.hits[0].object_id == ids[0]


def test_hybrid_excludes_tombstoned_object(tmp_path):
    texts = ["弟弟的生日是五月三号", "妈妈喜欢吃辣的川菜"]
    store, index, ids = _build(tmp_path, texts)
    vec = _vector_index(
        tmp_path,
        store,
        StubProvider(
            {
                "弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0],
                "妈妈喜欢吃辣的川菜": [0.0, 1.0, 0.0, 0.0],
                "家里老幺的周年纪念日": [1.0, 0.0, 0.0, 0.0],
            }
        ),
    )
    assert ids[0] in {
        h.object_id
        for h in index.hybrid_recall(
            "家里老幺的周年纪念日", vector_index=vec, subject="resident-1", limit=10
        ).hits
    }

    store.prune(ids[0], authz_ref="hybrid.recall.test", reason="test retraction")
    assert index.catch_up() >= 0
    assert vec.catch_up() >= 0

    hy = index.hybrid_recall(
        "家里老幺的周年纪念日", vector_index=vec, subject="resident-1", limit=10
    )
    assert ids[0] not in {h.object_id for h in hy.hits}
    kw = index.recall_candidates(
        "弟弟过生日", subject="resident-1", limit=10
    )
    assert ids[0] not in {h.object_id for h in kw.hits}


# ---------------------------------------------------------------------------
# Proactive recommender wiring
# ---------------------------------------------------------------------------


def test_recommend_with_vector_index_uses_hybrid(tmp_path):
    from aios_core.recommendation.proactive import ProactiveMemoryRecommender

    texts = [
        "弟弟的生日是五月三号",
        "妈妈喜欢吃辣的川菜",
        "下周三去上海出差",
    ]
    store, index, ids = _build(tmp_path, texts)
    vec = _vector_index(
        tmp_path,
        store,
        StubProvider(
            {
                "弟弟的生日是五月三号": [1.0, 0.0, 0.0, 0.0],
                "妈妈喜欢吃辣的川菜": [0.0, 1.0, 0.0, 0.0],
                "下周三去上海出差": [0.0, 0.0, 1.0, 0.0],
                "家里老幺的周年纪念日": [1.0, 0.0, 0.0, 0.0],
            }
        ),
    )
    recommender = ProactiveMemoryRecommender(index=index, store=store)

    # Keyword-only: the paraphrase query shares no token with the target.
    kw_bundle = recommender.recommend(current_topic="家里老幺的周年纪念日")
    assert ids[0] not in {c.object_id for c in kw_bundle.cards}

    hy_bundle = recommender.recommend(
        current_topic="家里老幺的周年纪念日", vector_index=vec
    )
    assert hy_bundle.cards[0].object_id == ids[0]
    assert hy_bundle.cards[0].match_reason == "vector_semantic_match"

    # Without a vector index the recommender is unchanged.
    kw_bundle2 = recommender.recommend(current_topic="弟弟过生日")
    assert kw_bundle2.cards[0].object_id == ids[0]
    assert kw_bundle2.cards[0].match_reason == "current_topic_index_overlap"


# ---------------------------------------------------------------------------
# Offline evaluation with the real provider (skipped without the model)
# ---------------------------------------------------------------------------

# 8 topics x 6 observations. Each topic has one "target" observation that
# answers the queries; the other five are same-topic distractors.
EVAL_TOPICS: list[tuple[str, list[str], list[str]]] = [
    (
        "birthday",
        [
            "弟弟的生日是五月三号",
            "弟弟喜欢巧克力蛋糕",
            "弟弟去年生日在家里过的",
            "弟弟说生日不要办得太隆重",
            "弟弟的生日礼物还没买",
            "妈妈记得弟弟的生日",
        ],
        ["弟弟过生日是哪天", "家里最小的孩子每年几月几号过", "老幺几号庆生"],
    ),
    (
        "food",
        [
            "妈妈喜欢吃辣的川菜",
            "妈妈不吃香菜",
            "妈妈做饭喜欢放很多辣椒",
            "妈妈说川菜馆那家水煮鱼最好吃",
            "妈妈最近在学做麻婆豆腐",
            "爸爸不喜欢吃辣",
        ],
        ["妈妈喜欢吃什么菜", "家里那位无辣不欢的女士偏爱哪种风味", "那位无辣不欢的人爱吃什么菜系"],
    ),
    (
        "travel",
        [
            "下周三去上海出差",
            "上海的机票已经订好了",
            "出差要带两套西装",
            "上海的客户约在周四上午见面",
            "这次出差大概待三天",
            "上次去北京出差是上个月",
        ],
        ["下周去哪出差", "过几天要飞去哪个城市开会", "那天要去哪个城市"],
    ),
    (
        "project",
        [
            "新项目下个月启动",
            "项目组一共有五个人",
            "项目预算已经批下来了",
            "新项目的负责人是老张",
            "项目第一阶段要在年底前完成",
            "上一个项目上周刚结项",
        ],
        ["新项目什么时候启动", "那个即将开工的活儿几时开始", "那个活儿几时动工"],
    ),
    (
        "health",
        [
            "最近膝盖有点疼",
            "医生说要少爬楼梯",
            "每天早上慢跑半小时",
            "膝盖疼了快两周了",
            "医生开了外用的药膏",
            "上周体检结果都正常",
        ],
        ["膝盖怎么了", "腿关节有啥毛病", "腿疼了多久"],
    ),
    (
        "hobby",
        [
            "周末喜欢去钓鱼",
            "上周钓到一条三斤重的鲫鱼",
            "钓鱼的鱼竿是新买的",
            "周末钓鱼一般去郊外的水库",
            "钓鱼要早上五点就出发",
            "最近在学做木工",
        ],
        ["周末喜欢干什么", "闲暇时最爱去水边做什么", "休息日的消遣是什么"],
    ),
    (
        "family",
        [
            "女儿今年上小学二年级",
            "女儿的数学成绩很好",
            "女儿每天放学后去练钢琴",
            "女儿最喜欢的老师是王老师",
            "女儿下个月要参加合唱比赛",
            "儿子在上幼儿园",
        ],
        ["女儿上几年级", "家里的小姑娘念书念到第几年了", "小姑娘念到第几年了"],
    ),
    (
        "finance",
        [
            "房贷每个月还八千块",
            "房贷还有十五年还清",
            "这个月工资涨了两千",
            "房贷利率最近降了一点",
            "打算提前还一部分房贷",
            "上个月的奖金发下来了",
        ],
        ["房贷每个月还多少", "每月按揭要交多少钱", "每月要还银行多少钱"],
    ),
]

# Per topic, the three queries are (exact, paraphrase, vague). Paraphrase and
# vague queries are constructed to share NO token with the target text.
QUERY_KIND = ("exact", "paraphrase", "vague")


def _recall_at_k(hits: list[str], target: str, k: int) -> float:
    return 1.0 if target in hits[:k] else 0.0


def _reciprocal_rank(hits: list[str], target: str) -> float:
    if target not in hits:
        return 0.0
    return 1.0 / (hits.index(target) + 1)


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


def test_offline_eval_real_provider(tmp_path, capsys):
    """Offline eval: keyword-only vs hybrid on 48 observations, 24 queries.

    Skipped (not failed) when the embedding model cannot be loaded, so a
    clean checkout without the model cache still passes the suite.
    """
    FastEmbedProvider = _load_fastembed_provider()
    # Prefer the durable model cache over fastembed's /tmp default.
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

    store = SQLiteWorldStore(tmp_path / "world.db")
    targets: dict[str, str] = {}
    for _topic, docs, _queries in EVAL_TOPICS:
        targets[docs[0]] = _commit_observation(store, docs[0])
        for doc in docs[1:]:
            _commit_observation(store, doc)
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() == 48
    vec = WorldVectorIndex(tmp_path / "vectors.db", store=store, provider=provider)
    assert vec.rebuild() == 48

    rows: list[dict] = []
    for topic, docs, queries in EVAL_TOPICS:
        target_id = targets[docs[0]]
        for kind, query in zip(QUERY_KIND, queries):
            if kind != "exact":
                # Construction check: paraphrase/vague queries must share no
                # token with the target text, or the subset is meaningless.
                assert not (tokens_for(query) & tokens_for(docs[0])), (
                    f"{topic}/{kind} query shares tokens with its target: {query!r}"
                )
            kw_hits = [
                h.object_id
                for h in index.recall_candidates(
                    query, subject="resident-1", limit=10
                ).hits
            ]
            hy_hits = [
                h.object_id
                for h in index.hybrid_recall(
                    query, vector_index=vec, subject="resident-1", limit=10
                ).hits
            ]
            rows.append(
                {
                    "topic": topic,
                    "kind": kind,
                    "query": query,
                    "kw_r5": _recall_at_k(kw_hits, target_id, 5),
                    "kw_r10": _recall_at_k(kw_hits, target_id, 10),
                    "kw_mrr": _reciprocal_rank(kw_hits, target_id),
                    "hy_r5": _recall_at_k(hy_hits, target_id, 5),
                    "hy_r10": _recall_at_k(hy_hits, target_id, 10),
                    "hy_mrr": _reciprocal_rank(hy_hits, target_id),
                }
            )

    def _mean(rows_subset: list[dict], key: str) -> float:
        return sum(r[key] for r in rows_subset) / len(rows_subset)

    print("\n--- step 1 offline eval: keyword-only vs hybrid (48 docs, 24 queries) ---")
    print(f"{'subset':<12}{'n':>3}  {'kw R@5':>7}{'hy R@5':>7}  {'kw R@10':>8}{'hy R@10':>8}  {'kw MRR':>7}{'hy MRR':>7}")
    for label, subset in [
        ("all", rows),
        ("exact", [r for r in rows if r["kind"] == "exact"]),
        ("paraphrase", [r for r in rows if r["kind"] == "paraphrase"]),
        ("vague", [r for r in rows if r["kind"] == "vague"]),
    ]:
        print(
            f"{label:<12}{len(subset):>3}  "
            f"{_mean(subset, 'kw_r5'):>7.3f}{_mean(subset, 'hy_r5'):>7.3f}  "
            f"{_mean(subset, 'kw_r10'):>8.3f}{_mean(subset, 'hy_r10'):>8.3f}  "
            f"{_mean(subset, 'kw_mrr'):>7.3f}{_mean(subset, 'hy_mrr'):>7.3f}"
        )
    for r in rows:
        if r["hy_r5"] < r["kw_r5"] or r["hy_mrr"] < r["kw_mrr"]:
            print(
                f"  regressed: {r['topic']}/{r['kind']} {r['query']!r} "
                f"kw R@5={r['kw_r5']:.0f} hy R@5={r['hy_r5']:.0f} "
                f"kw MRR={r['kw_mrr']:.2f} hy MRR={r['hy_mrr']:.2f}"
            )

    # Acceptance bars.
    assert _mean(rows, "hy_r5") > _mean(rows, "kw_r5"), "hybrid must win overall R@5"
    assert _mean(rows, "hy_mrr") >= _mean(rows, "kw_mrr"), "hybrid MRR must not drop"
    para = [r for r in rows if r["kind"] == "paraphrase"]
    assert _mean(para, "hy_r5") > _mean(para, "kw_r5"), "hybrid must win paraphrase R@5"
    exact = [r for r in rows if r["kind"] == "exact"]
    assert _mean(exact, "hy_r5") >= _mean(exact, "kw_r5") - 0.05, (
        "keyword path must not regress on exact queries"
    )
