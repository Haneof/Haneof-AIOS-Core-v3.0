from datetime import timedelta

from aios_core.contracts.enums import SourceClass
from aios_core.contracts.time import utc_now
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.ingest.reality import RealityIngestService, RealityRecord, SourceAdapterSpec
from aios_core.ingest.sensor_pipeline import WearableSensorPipeline
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


def test_wearable_observations_keep_dimensions_and_reach_scheduler_summaries(tmp_path):
    db = tmp_path / "sensor-world.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    pipeline = WearableSensorPipeline(store, subject_id="user_1", index=index)
    now = utc_now()

    _, motion = pipeline.ingest_imu_stream(
        [(i * 20_000, 1.0 + (i % 3) * 0.05) for i in range(5_000)]
    )
    _, vitals = pipeline.ingest_ppg_stream(
        [
            (now + timedelta(seconds=i), 70.0 + (i % 4) * 0.5)
            for i in range(3_600)
        ]
    )
    _, audio = pipeline.ingest_audio_event(
        transcript="今天确认了传感器数据需要进入独立维度。",
    )
    _, camera = pipeline.ingest_camera_snapshot(
        caption="办公室白板上的 AIOS 多维记忆结构",
        quality_score=0.9,
    )

    assert motion and vitals and audio is not None and camera is not None
    assert index.watermark() == store.current_world_revision()
    expected = {
        "dim:wearable_motion",
        "dim:wearable_vitals",
        "dim:wearable_audio",
        "dim:wearable_camera",
    }
    observations = [*motion, *vitals, audio, camera]
    for observation in observations:
        payload = store.get_payload(observation.object_id)
        assert payload["metadata"]["dimension"] in expected
        assert payload["metadata"]["source_family"] == "wearable_sensor"

    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"{prepared.dimension} received {len(prepared.sources)} source observations"
        ),
        subject_id="user_1",
        enable_daily_digest=False,
    )

    discovered = set(scheduler.active_dimensions())
    assert expected.issubset(discovered)
    assert "dim_unclassified" not in discovered

    scheduled = scheduler.run_due(
        now=now + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=tuple(sorted(expected)),
        max_jobs=16,
    )
    committed_summaries = [
        store.get_payload(commit.object_id, revision=commit.revision)
        for commit in scheduled.commits
    ]
    assert {
        summary["metadata"]["dimension"] for summary in committed_summaries
    } == expected

    for summary in committed_summaries:
        assert summary["summary_status"] == "current"
        assert summary["metadata"]["dimension"] in expected
        assert summary["source_refs"]


def test_sensor_reality_and_conversation_sources_share_dimension_summary_pipeline(tmp_path):
    db = tmp_path / "unified-source-world.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    pipeline = WearableSensorPipeline(store, subject_id="user_1", index=index)
    now = utc_now()

    _, motion = pipeline.ingest_imu_stream(
        [(i * 20_000, 1.0 + (i % 3) * 0.05) for i in range(2_000)],
        started_at=now,
        device="band-imu-A",
    )
    # Wearable -> canonical Reality adapter -> shared keyword index is immediate.
    assert index.watermark() == store.current_world_revision()
    wearable_search = index.recall_candidates(
        "wearable",
        subject="user_1",
        dimension="dim:wearable_motion",
        object_types=("observation",),
        limit=20,
    )
    assert {hit.object_id for hit in wearable_search.hits}.issuperset(
        {item.object_id for item in motion}
    )

    reality = RealityIngestService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    weather = reality.ingest_record(
        SourceAdapterSpec(
            adapter_id="weather.station.v1",
            source_kind="temperature_sensor",
            dimension="dim:ambient_temperature",
            source_class=SourceClass.SENSOR,
            default_modality="numeric",
        ),
        RealityRecord(
            external_record_id="station-A-2026-12-23T09:00",
            occurred_at=now,
            received_at=now,
            value={"celsius": 21.5},
            unit="C",
            source_locator="sensor://station-A/temperature/2026-12-23T09:00",
            provenance={"station_id": "station-A"},
        ),
    )
    conversation = ConversationIngestor(store, subject_id="user_1")
    turn = conversation.commit_turn(
        session_id="unified-source-summary",
        turn_index=1,
        user_text="上午确认了环境温度和运动状态数据都需要进入各自独立维度。",
        assistant_text="我会保留两类来源及其时间和来源身份，再分别总结。",
        occurred_at=now,
    )
    index.catch_up()

    expected = {
        "dim:wearable_motion",
        "dim:ambient_temperature",
        "dim:user_ai_interaction",
    }
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"{prepared.dimension} has {len(prepared.sources)} admitted sources"
        ),
        subject_id="user_1",
        enable_daily_digest=False,
    )
    discovered = set(scheduler.active_dimensions())
    assert expected.issubset(discovered)

    for item in motion:
        payload = store.get_payload(item.object_id)
        assert payload["metadata"]["adapter_id"] == "wearable.wearable_imu.v1"
        assert payload["metadata"]["source_digest"]
        assert payload["raw_locator"].startswith("wearable://user_1/")
    weather_payload = store.get_payload(weather.observation_id)
    assert weather_payload["metadata"]["adapter_id"] == "weather.station.v1"
    assert weather_payload["metadata"]["provenance"]["station_id"] == "station-A"
    assert weather_payload["raw_locator"].startswith("sensor://station-A/")
    for observation_id in (turn.user_observation_id, turn.assistant_observation_id):
        assert store.get_payload(observation_id)["metadata"]["dimension"] == "dim:user_ai_interaction"

    scheduled = scheduler.run_due(
        now=now + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=tuple(sorted(expected)),
        max_jobs=16,
    )
    summaries = [
        store.get_payload(commit.object_id, revision=commit.revision)
        for commit in scheduled.commits
    ]
    assert {item["metadata"]["dimension"] for item in summaries} == expected
    assert all(item["summary_status"] == "current" and item["source_refs"] for item in summaries)

    summary_by_dimension = {
        item["metadata"]["dimension"]: item for item in summaries
    }
    assert set(summary_by_dimension) == expected
    motion_source_ids = {item.object_id for item in motion}
    conversation_source_ids = {
        turn.user_observation_id,
        turn.assistant_observation_id,
    }
    for source_id in motion_source_ids:
        assert any(
            ref["object_id"] == source_id
            for ref in summary_by_dimension["dim:wearable_motion"]["source_refs"]
        )
    assert any(
        ref["object_id"] == weather.observation_id
        for ref in summary_by_dimension["dim:ambient_temperature"]["source_refs"]
    )
    assert {
        ref["object_id"]
        for ref in summary_by_dimension["dim:user_ai_interaction"]["source_refs"]
    } == conversation_source_ids
