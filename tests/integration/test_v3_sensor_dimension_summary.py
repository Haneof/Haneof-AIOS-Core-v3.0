from datetime import timedelta

from aios_core.contracts.time import utc_now
from aios_core.ingest.sensor_pipeline import WearableSensorPipeline
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


def test_wearable_observations_keep_dimensions_and_reach_scheduler_summaries(tmp_path):
    db = tmp_path / "sensor-world.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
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
