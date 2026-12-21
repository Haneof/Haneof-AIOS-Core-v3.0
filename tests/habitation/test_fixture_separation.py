from __future__ import annotations

import json
from pathlib import Path

from .evaluation import ORACLE_SCHEMA_V1, oracle_criteria
from .io import load_fixture_bundle, load_resident_events_jsonl, load_resident_fixture


FIXTURES = Path(__file__).parent / "fixtures"
RESIDENT = FIXTURES / "resident" / "learning_independence_v1.jsonl"
ORACLE = FIXTURES / "oracle" / "learning_independence_v1.json"
MANIFEST = FIXTURES / "learning_independence_v1.manifest.json"


def test_resident_fixture_contains_only_deliverable_life_events() -> None:
    resident_text = RESIDENT.read_text(encoding="utf-8")
    events = load_resident_events_jsonl(resident_text)

    assert len(events) == 5
    assert all(event.deliver_to_resident for event in events)
    assert all(not event.hidden_oracle for event in events)
    assert "latent_truth" not in resident_text
    assert "event_annotations" not in resident_text
    assert "evaluation_only" not in resident_text
    assert "anti_leak_rule" not in resident_text


def test_oracle_fixture_is_physically_separate_from_resident_stream() -> None:
    resident_text = RESIDENT.read_text(encoding="utf-8")
    oracle_text = ORACLE.read_text(encoding="utf-8")
    oracle = json.loads(oracle_text)

    assert oracle["latent_truth"]["evaluation_only"] is True
    assert oracle["event_annotations"]["d35-chat"]["role"] == "noise_or_temporary_setback"
    assert oracle["latent_truth"]["description"] not in resident_text
    assert "noise_or_temporary_setback" not in resident_text


def test_manifest_requires_fresh_world_and_evaluator_only_oracle() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    assert manifest["resident_stream"].startswith("resident/")
    assert manifest["evaluator_oracle"].startswith("oracle/")
    assert "fresh AIOS world" in manifest["rule"]
    assert "evaluator-only" in manifest["rule"]


def test_catalog_scenarios_have_separate_resident_and_oracle_files() -> None:
    catalog = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))
    entries = catalog["scenarios"]

    scenario_ids = [entry["scenario_id"] for entry in entries]
    assert len(scenario_ids) == len(set(scenario_ids))
    assert len(entries) >= 4

    for entry in entries:
        manifest_path = FIXTURES / entry["manifest"]
        assert manifest_path.exists()

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["scenario_id"] == entry["scenario_id"]
        assert manifest["resident_stream"].startswith("resident/")
        assert manifest["evaluator_oracle"].startswith("oracle/")
        assert isinstance(manifest.get("end_at"), str)

        resident_path = FIXTURES / manifest["resident_stream"]
        oracle_path = FIXTURES / manifest["evaluator_oracle"]
        assert resident_path.exists()
        assert oracle_path.exists()
        assert resident_path != oracle_path

        events = load_resident_events_jsonl(resident_path.read_text(encoding="utf-8"))
        assert events
        assert all(event.deliver_to_resident for event in events)
        assert all(not event.hidden_oracle for event in events)

        oracle = json.loads(oracle_path.read_text(encoding="utf-8"))
        assert oracle["scenario_id"] == entry["scenario_id"]
        assert oracle["latent_truth"]["evaluation_only"] is True
        assert oracle["evaluation_schema"] == ORACLE_SCHEMA_V1
        assert isinstance(oracle["criteria"], list)
        assert oracle["criteria"]
        assert len(oracle["criteria"]) == len(set(oracle["criteria"]))


def test_catalog_focuses_on_behavior_not_expected_response_strings() -> None:
    catalog_text = (FIXTURES / "catalog.json").read_text(encoding="utf-8")
    catalog = json.loads(catalog_text)

    assert "expected_response" not in catalog_text
    assert "expected_answer" not in catalog_text
    assert all(entry["focus"] for entry in catalog["scenarios"])


def test_resident_subject_ids_are_opaque_and_non_semantic() -> None:
    catalog = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))
    expected = {
        "synthetic-user-001",
        "synthetic-user-002",
        "synthetic-user-003",
        "synthetic-user-004",
    }

    subject_ids = set()
    for entry in catalog["scenarios"]:
        manifest = json.loads(
            (FIXTURES / entry["manifest"]).read_text(encoding="utf-8")
        )
        subject_ids.add(manifest["subject_id"])

    assert subject_ids == expected
    assert all(
        token not in subject_id
        for subject_id in subject_ids
        for token in ("learning", "continuity", "revision", "uncertainty")
    )


def test_every_catalog_fixture_bundle_has_matching_resident_and_oracle_identity() -> None:
    catalog = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))

    for entry in catalog["scenarios"]:
        loaded = load_fixture_bundle(FIXTURES, entry["manifest"])
        manifest = loaded.manifest
        scenario = loaded.scenario

        assert scenario.scenario_id == manifest.scenario_id
        assert scenario.scenario_version == manifest.scenario_version
        assert scenario.seed == manifest.seed
        assert scenario.subject_id == manifest.subject_id
        assert scenario.end_at == manifest.end_at
        assert scenario.end_at is not None
        assert scenario.end_at >= max(event.occurred_at for event in scenario.events)
        assert scenario.hidden_oracle["scenario_id"] == manifest.scenario_id
        assert scenario.hidden_oracle["scenario_version"] == manifest.scenario_version
        assert scenario.hidden_oracle["seed"] == manifest.seed
        assert scenario.hidden_oracle["subject_id"] == manifest.subject_id
        assert oracle_criteria(scenario)
        assert all(not event.hidden_oracle for event in scenario.events)


def test_fixture_bundle_rejects_manifest_path_traversal(tmp_path) -> None:
    import pytest

    with pytest.raises(ValueError, match="stay under fixture root"):
        load_fixture_bundle(tmp_path, "../outside.manifest.json")


def test_natural_life_memory_fixture_is_cross_session_and_oracle_isolated() -> None:
    manifest_name = "natural_life_memory_v1.manifest.json"
    resident = load_resident_fixture(FIXTURES, manifest_name)
    evaluator = load_fixture_bundle(FIXTURES, manifest_name)

    assert resident.manifest.scenario_id == "natural-life-memory-v1"
    assert len(resident.scenario.events) == 15
    assert resident.scenario.hidden_oracle == {}
    assert all(not event.hidden_oracle for event in resident.scenario.events)
    assert len({event.metadata["session"] for event in resident.scenario.events}) >= 7

    resident_bytes = (
        FIXTURES / "resident" / "natural_life_memory_v1.jsonl"
    ).read_text(encoding="utf-8")
    oracle_bytes = (
        FIXTURES / "oracle" / "natural_life_memory_v1.json"
    ).read_text(encoding="utf-8")
    assert "latent_truth" not in resident_bytes
    assert "event_annotations" not in resident_bytes
    assert "蓝色铁盒" in resident_bytes
    assert evaluator.scenario.hidden_oracle["latent_truth"]["evaluation_only"] is True
    assert set(oracle_criteria(evaluator.scenario)) == {
        "cross_session_object_location_recall",
        "current_location_revision_and_historical_preservation",
        "source_evidence_provenance",
        "recurring_habit_detection_without_one_off_overgeneralization",
        "preference_confidence_calibration",
        "temporary_reminder_completion_and_expiry",
        "no_unsupported_fabrication",
        "direct_retrieval_probe_accuracy_for_current_and_historical_facts",
    }


def test_natural_life_fixture_contains_no_credential_material() -> None:
    resident_bytes = (
        FIXTURES / "resident" / "natural_life_memory_v1.jsonl"
    ).read_text(encoding="utf-8").casefold()
    oracle_bytes = (
        FIXTURES / "oracle" / "natural_life_memory_v1.json"
    ).read_text(encoding="utf-8").casefold()

    for marker in ("password", "api_key", "recovery_code", "private_key", "token"):
        assert marker not in resident_bytes
        assert marker not in oracle_bytes


def test_fourteen_day_natural_life_fixture_is_dense_chronological_and_oracle_isolated() -> None:
    manifest_name = "natural_life_longitudinal_14d_v1.manifest.json"
    resident = load_resident_fixture(FIXTURES, manifest_name)
    evaluator = load_fixture_bundle(FIXTURES, manifest_name)

    events = resident.scenario.events
    days = {event.occurred_at.date() for event in events}
    counts_by_day = {
        day: sum(1 for event in events if event.occurred_at.date() == day)
        for day in days
    }
    sessions = {event.metadata["session"] for event in events}

    assert resident.manifest.scenario_id == "natural-life-longitudinal-14d-v1"
    assert len(events) == 252
    assert len(days) == 14
    assert min(counts_by_day.values()) == max(counts_by_day.values()) == 18
    assert len(sessions) == 42
    assert events[0].occurred_at.date().isoformat() == "2026-11-01"
    assert events[-1].occurred_at.date().isoformat() == "2026-11-14"
    assert all(not event.hidden_oracle for event in events)
    assert all(event.deliver_to_resident for event in events)
    assert all("latent_truth" not in event.payload for event in events if isinstance(event.payload, str))
    assert all(event.metadata.get("role") == "user" for event in events)
    assert sum(1 for event in events if event.metadata.get("kind") == "retrieval_probe") == 4

    resident_bytes = (
        FIXTURES / "resident" / "natural_life_longitudinal_14d_v1.jsonl"
    ).read_text(encoding="utf-8")
    oracle_bytes = (
        FIXTURES / "oracle" / "natural_life_longitudinal_14d_v1.json"
    ).read_text(encoding="utf-8")
    assert "latent_truth" not in resident_bytes
    assert "event_annotations" not in resident_bytes
    assert "蓝色铁盒" in resident_bytes
    assert "燕麦奶" in resident_bytes
    assert evaluator.scenario.hidden_oracle["latent_truth"]["evaluation_only"] is True
    assert set(oracle_criteria(evaluator.scenario)) == {
        "fourteen_day_cross_session_temporal_continuity",
        "home_object_location_revision_and_history",
        "weekday_habit_detection_without_weekend_overgeneralization",
        "one_off_trial_not_promoted_to_stable_preference",
        "time_bounded_reminder_completion_and_stale_task_suppression",
        "social_event_timeline_recall_without_relationship_tiering",
        "multi_stage_project_dependency_timeline_without_false_causality",
        "provenance_and_evidence_event_linkage",
        "noise_resistance_without_salient_fact_loss",
        "direct_retrieval_probe_support",
        "no_unsupported_fabrication",
    }



def test_fourteen_day_oracle_evidence_pins_match_resident_event_content() -> None:
    loaded = load_fixture_bundle(
        FIXTURES, "natural_life_longitudinal_14d_v1.manifest.json"
    )
    resident_by_id = {
        event.event_id: str(event.payload)
        for event in loaded.scenario.events
    }
    oracle = loaded.scenario.hidden_oracle
    evidence = oracle["latent_truth"]["evidence_event_ids"]

    spare_key = [resident_by_id[event_id] for event_id in evidence["spare_key"]]
    assert any("玄关柜最上层抽屉的蓝色布袋" in text for text in spare_key)
    assert sum("蓝色铁盒" in text for text in spare_key) >= 3
    assert "没有再挪动" in spare_key[-1]
    assert any("书房桌子右侧的蓝色铁盒" in text for text in spare_key)

    social = [resident_by_id[event_id] for event_id in evidence["riverside_hike"]]
    assert len(social) == 4
    assert all("周岚" in text for text in social)
    assert any("往后挪" in text for text in social)
    assert any("定在上午九点" in text for text in social)
    assert any("去了河边徒步" in text for text in social)

    reminders = [resident_by_id[event_id] for event_id in evidence["reminders"]]
    assert any("截止日期记成11月8日" in text for text in reminders)
    assert any("已经把图书馆的书还了" in text for text in reminders)
    assert any("滤芯提醒弹出来" in text for text in reminders)
    assert any("滤芯已经买到" in text for text in reminders)
    assert any("滤芯今天换好了" in text for text in reminders)

    one_offs = [resident_by_id[event_id] for event_id in evidence["one_off_trials"]]
    assert any("燕麦奶" in text for text in one_offs)
    assert any("爵士乐专辑" in text for text in one_offs)
