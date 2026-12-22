from datetime import datetime, timedelta, timezone
import pytest

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import (
    DimensionCurvePoint,
    DimensionDefinition,
    EvidenceSet,
    ObjectRef,
    Observation,
    Summary,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent
from aios_core.curves.dimension_curve import DimensionCurveTracker
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 10, 19, 10, 0, tzinfo=timezone.utc)


def _seed_dim(store: SQLiteWorldStore, dim_id: str = "dim_energy") -> DimensionDefinition:
    dim = DimensionDefinition(
        object_id=dim_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test",
        name="精力与认知负荷",
        description="用户精力水平与负荷度量",
        data_shape="scalar",
    )
    op = OperationRequest(
        operation_name="test.seed_dim",
        expected_world_revision=0,
        reason="seed dimension for curve testing",
        idempotency_key=f"seed_{dim_id}",
        source_class=SourceClass.USER,
    )
    store.commit([dim], op)
    return dim


def test_record_single_and_sequential_curve_points(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    dim = _seed_dim(store)
    tracker = DimensionCurveTracker(store=store)

    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    # Point 1: Day 0
    r1 = tracker.record_point(
        dimension_ref=dim_ref,
        point_time=NOW,
        value=10.0,
        granularity="day",
    )
    assert r1.value == 10.0
    assert r1.velocity is None
    assert r1.acceleration is None

    # Point 2: Day 1 (+2.0 in 1 day => velocity = 2.0)
    r2 = tracker.record_point(
        dimension_ref=dim_ref,
        point_time=NOW + timedelta(days=1),
        value=12.0,
        granularity="day",
    )
    assert r2.value == 12.0
    assert pytest.approx(r2.velocity, rel=1e-3) == 2.0
    assert r2.acceleration is None

    # Point 3: Day 2 (+3.0 in 1 day => velocity = 3.0, acceleration = 3.0 - 2.0 = 1.0)
    r3 = tracker.record_point(
        dimension_ref=dim_ref,
        point_time=NOW + timedelta(days=2),
        value=15.0,
        granularity="day",
    )
    assert r3.value == 15.0
    assert pytest.approx(r3.velocity, rel=1e-3) == 3.0
    assert pytest.approx(r3.acceleration, rel=1e-3) == 1.0

    points = tracker.query_points(dim.object_id, ascending=True)
    assert len(points) == 3
    assert points[0].value == 10.0
    assert points[1].value == 12.0
    assert points[2].value == 15.0


def test_constitution_ch7_art23_forbids_raw_sensor_derivatives(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = DimensionCurveTracker(store=store)

    # Seed a raw sensor observation
    obs = Observation(
        object_id="obs_heart_rate_raw",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="sensor_driver",
        source_kind="heart_rate_sensor",
        modality="ppg",
        value=78,
        unit="bpm",
    )
    op = OperationRequest(
        operation_name="test.seed_obs",
        expected_world_revision=0,
        reason="seed raw sensor observation",
        idempotency_key="seed_obs_1",
        source_class=SourceClass.SENSOR,
    )
    store.commit([obs], op)

    # Attempt to calculate cognitive derivatives on raw sensor observation
    obs_ref = ObjectRef(object_id=obs.object_id, revision=1)
    with pytest.raises(ValueError, match="Constitution Ch.7 Art.23 violation: derivatives strictly forbidden on raw sensor layer"):
        tracker.record_point(
            dimension_ref=obs_ref,
            point_time=NOW + timedelta(days=1),
            value=82.0,
        )


def test_detect_inflection_points(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    dim = _seed_dim(store, dim_id="dim_productivity")
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    # Ascending then descending trajectory (creates a local PEAK)
    # Day 0: 5.0
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW, value=5.0)
    # Day 1: 10.0 (vel = +5.0)
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=1), value=10.0)
    # Day 2: 12.0 (vel = +2.0)
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=2), value=12.0)
    # Day 3: 8.0 (vel = -4.0) -> switches from +2.0 to -4.0 => PEAK at Day 2
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=3), value=8.0)
    # Day 4: 4.0 (vel = -4.0)
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=4), value=4.0)

    inflections = tracker.detect_inflection_points(dim.object_id, curvature_threshold=0.5)
    assert len(inflections) >= 1
    peaks = [inf for inf in inflections if inf.inflection_type == "PEAK"]
    assert len(peaks) == 1
    assert peaks[0].value == 12.0
    assert "trajectory shifting downward" in peaks[0].description


def test_detect_burnout_risk(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    dim = _seed_dim(store, dim_id="dim_vitality")
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    # 4 consecutive days of steep drop
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW, value=100.0)
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=1), value=80.0)
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=2), value=60.0)
    tracker.record_point(dimension_ref=dim_ref, point_time=NOW + timedelta(days=3), value=35.0)

    burnout = tracker.detect_burnout_risk(dim.object_id, consecutive_declines=3, velocity_threshold=-5.0)
    assert burnout["burnout_detected"] is True
    assert burnout["severity"] in {"HIGH", "CRITICAL"}
    assert "consecutive declining periods" in burnout["reason"]
    assert "proactive" in burnout["suggested_action"]


def test_anomaly_detection_with_description_requirement(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    dim = _seed_dim(store, dim_id="dim_focus")
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    # Anomaly flagged manually with description works
    r = tracker.record_point(
        dimension_ref=dim_ref,
        point_time=NOW,
        value=50.0,
        anomaly_flag=True,
        anomaly_description="Sudden drop due to severe migraine",
    )
    assert r.anomaly_flag is True

    # Pinned revision required on dimension_ref
    unpinned_ref = ObjectRef(object_id=dim.object_id)
    with pytest.raises(ValueError, match="dimension_ref requires pinned ObjectRef revision"):
        tracker.record_point(
            dimension_ref=unpinned_ref,
            point_time=NOW + timedelta(days=1),
            value=55.0,
        )


def _seed_summary(
    store: SQLiteWorldStore,
    *,
    summary_id: str,
    subject_id: str = "user_1",
) -> Summary:
    summary = Summary(
        object_id=summary_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test",
        summary_time=TemporalExtent.point(NOW),
        granularity="day",
        content="summary evidence",
        source_world_revision=store.current_world_revision(),
    )
    store.commit(
        [summary],
        OperationRequest(
            operation_name="test.seed_summary",
            expected_world_revision=store.current_world_revision(),
            reason="seed summary reference",
            idempotency_key=f"seed-summary-{summary_id}",
            source_class=SourceClass.USER,
        ),
    )
    return summary


def _seed_evidence_set(
    store: SQLiteWorldStore,
    *,
    evidence_id: str,
    subject_id: str = "user_1",
) -> EvidenceSet:
    member_id = f"obs_{evidence_id}_member"
    member = Observation(
        object_id=member_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:evidence_member",
        source_kind="test",
        modality="text",
        value="evidence-set member",
    )
    store.commit(
        [member],
        OperationRequest(
            operation_name="test.seed_evidence_member",
            expected_world_revision=store.current_world_revision(),
            reason="seed evidence-set member",
            idempotency_key=f"seed-evidence-member-{evidence_id}",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id=evidence_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test",
        purpose="dimension curve provenance test",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=NOW,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=member_id, revision=1)],
        selection_method="explicit_test_selection",
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_evidence_set",
            expected_world_revision=store.current_world_revision(),
            reason="seed evidence-set reference",
            idempotency_key=f"seed-evidence-{evidence_id}",
            source_class=SourceClass.USER,
        ),
    )
    return evidence


def _seed_curve_history(
    store: SQLiteWorldStore,
    *,
    dimension_ref: ObjectRef,
    values: list[float],
    velocities: list[float | None] | None = None,
) -> None:
    velocities = velocities or [None] * len(values)
    assert len(velocities) == len(values)
    points = []
    for index, value in enumerate(values):
        point_time = NOW + timedelta(days=index)
        velocity = velocities[index]
        points.append(
            DimensionCurvePoint(
                object_id=f"dcp_{dimension_ref.object_id}_{index}",
                subject_id="user_1",
                occurred=TemporalExtent.point(point_time),
                learned_at=point_time,
                recorded_at=point_time,
                created_by="test",
                dimension_ref=dimension_ref,
                point_time=point_time,
                value=value,
                velocity=velocity,
                acceleration=None,
            )
        )
    store.commit(
        points,
        OperationRequest(
            operation_name="test.seed_curve_history",
            expected_world_revision=store.current_world_revision(),
            reason="seed dimension curve history",
            idempotency_key=f"seed-history-{dimension_ref.object_id}-{len(values)}",
            source_class=SourceClass.USER,
        ),
    )


def test_dimension_ref_requires_dimension_definition_and_subject_scope(tmp_path):
    store = SQLiteWorldStore(tmp_path / "typed-dimension.db")
    tracker = DimensionCurveTracker(store=store)
    summary = _seed_summary(store, summary_id="summary_not_a_dimension")
    with pytest.raises(ValueError, match="dimension_ref must reference a DimensionDefinition"):
        tracker.record_point(
            dimension_ref=ObjectRef(object_id=summary.object_id, revision=1),
            point_time=NOW + timedelta(days=1),
            value=1.0,
        )

    foreign = _seed_dim_for_subject(store, dim_id="dim_foreign", subject_id="user_2")
    with pytest.raises(ValueError, match="dimension_ref crosses runtime subject scope"):
        tracker.record_point(
            dimension_ref=ObjectRef(object_id=foreign.object_id, revision=1),
            point_time=NOW + timedelta(days=1),
            value=1.0,
        )


def _seed_dim_for_subject(
    store: SQLiteWorldStore,
    *,
    dim_id: str,
    subject_id: str,
) -> DimensionDefinition:
    dim = DimensionDefinition(
        object_id=dim_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test",
        name="foreign dimension",
        description="subject boundary fixture",
        data_shape="scalar",
    )
    store.commit(
        [dim],
        OperationRequest(
            operation_name="test.seed_foreign_dimension",
            expected_world_revision=store.current_world_revision(),
            reason="seed cross-subject dimension reference",
            idempotency_key=f"seed-foreign-dimension-{dim_id}",
            source_class=SourceClass.USER,
        ),
    )
    return dim


@pytest.mark.parametrize(
    ("reference_kind", "expected_error"),
    [
        ("summary_wrong_type", "source_summary_ref must reference summary"),
        ("evidence_wrong_type", "source_evidence_set_ref must reference evidence_set"),
        ("summary_cross_subject", "source_summary_ref crosses runtime subject scope"),
        ("evidence_cross_subject", "source_evidence_set_ref crosses runtime subject scope"),
    ],
)
def test_optional_provenance_refs_require_exact_type_and_subject(
    tmp_path,
    reference_kind,
    expected_error,
):
    store = SQLiteWorldStore(tmp_path / f"{reference_kind}.db")
    dim = _seed_dim(store)
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    if reference_kind == "summary_wrong_type":
        ref = ObjectRef(
            object_id=_seed_evidence_set(store, evidence_id="evidence_as_summary").object_id,
            revision=1,
        )
        kwargs = {"source_summary_ref": ref}
    elif reference_kind == "evidence_wrong_type":
        ref = ObjectRef(
            object_id=_seed_summary(store, summary_id="summary_as_evidence").object_id,
            revision=1,
        )
        kwargs = {"source_evidence_set_ref": ref}
    elif reference_kind == "summary_cross_subject":
        ref = ObjectRef(
            object_id=_seed_summary(
                store, summary_id="foreign_summary", subject_id="user_2"
            ).object_id,
            revision=1,
        )
        kwargs = {"source_summary_ref": ref}
    else:
        ref = ObjectRef(
            object_id=_seed_evidence_set(
                store, evidence_id="foreign_evidence", subject_id="user_2"
            ).object_id,
            revision=1,
        )
        kwargs = {"source_evidence_set_ref": ref}

    before = store.current_world_revision()
    with pytest.raises(ValueError, match=expected_error):
        tracker.record_point(
            dimension_ref=dim_ref,
            point_time=NOW + timedelta(days=1),
            value=1.0,
            **kwargs,
        )
    assert store.current_world_revision() == before


def test_valid_dimension_summary_and_evidence_refs_are_persisted(tmp_path):
    store = SQLiteWorldStore(tmp_path / "valid-provenance.db")
    dim = _seed_dim(store)
    summary = _seed_summary(store, summary_id="valid_summary")
    evidence = _seed_evidence_set(store, evidence_id="valid_evidence")
    tracker = DimensionCurveTracker(store=store)

    receipt = tracker.record_point(
        dimension_ref=ObjectRef(object_id=dim.object_id, revision=1),
        point_time=NOW + timedelta(days=1),
        value=2.0,
        source_summary_ref=ObjectRef(object_id=summary.object_id, revision=1),
        source_evidence_set_ref=ObjectRef(object_id=evidence.object_id, revision=1),
    )
    payload = store.get_payload(receipt.point_id, revision=1)
    assert payload["source_summary_ref"] == {
        "object_id": summary.object_id,
        "revision": 1,
    }
    assert payload["source_evidence_set_ref"] == {
        "object_id": evidence.object_id,
        "revision": 1,
    }


def test_record_point_derivatives_use_newest_500_historical_points(tmp_path):
    store = SQLiteWorldStore(tmp_path / "latest-derivative.db")
    dim = _seed_dim(store, dim_id="dim_latest_derivative")
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    values = [0.0] * 500 + [1000.0]
    velocities = [None] + [0.0] * 499 + [1000.0]
    _seed_curve_history(store, dimension_ref=dim_ref, values=values, velocities=velocities)

    receipt = tracker.record_point(
        dimension_ref=dim_ref,
        point_time=NOW + timedelta(days=501),
        value=1001.0,
        granularity="day",
        anomaly_flag=True,
        anomaly_description="test point; anomaly detection intentionally disabled",
    )
    assert pytest.approx(receipt.velocity) == 1.0
    assert pytest.approx(receipt.acceleration) == -999.0


def test_inflection_detection_uses_newest_bounded_history(tmp_path):
    store = SQLiteWorldStore(tmp_path / "latest-inflection.db")
    dim = _seed_dim(store, dim_id="dim_latest_inflection")
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    # An early local peak exists in the first 100 points, but is outside the
    # newest 500-point analytical window after 600 points are written.
    values = [float(index) for index in range(600)]
    values[20] = 200.0
    values[21] = 19.0
    velocities: list[float | None] = [None]
    for index in range(1, len(values)):
        velocities.append(values[index] - values[index - 1])
    _seed_curve_history(store, dimension_ref=dim_ref, values=values, velocities=velocities)

    assert tracker.detect_inflection_points(dim.object_id) == []


def test_burnout_detection_uses_newest_bounded_history(tmp_path):
    store = SQLiteWorldStore(tmp_path / "latest-burnout.db")
    dim = _seed_dim(store, dim_id="dim_latest_burnout")
    tracker = DimensionCurveTracker(store=store)
    dim_ref = ObjectRef(object_id=dim.object_id, revision=1)

    values = [float(index) for index in range(497)] + [1000.0, 999.0, 998.0, 997.0]
    velocities: list[float | None] = [None]
    for index in range(1, len(values)):
        velocities.append(values[index] - values[index - 1])
    _seed_curve_history(store, dimension_ref=dim_ref, values=values, velocities=velocities)

    # The oldest 500-point slice ends with one rising and two falling points;
    # the newest 500-point slice ends with three falling points.
    burnout = tracker.detect_burnout_risk(
        dim.object_id,
        consecutive_declines=3,
        velocity_threshold=-0.5,
    )
    assert burnout["burnout_detected"] is True
    assert burnout["consecutive_declines"] == 3
