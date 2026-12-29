from __future__ import annotations

import pytest

from aios_core.cleaning.pipeline import (
    validate_first_pass_decisions,
    validate_second_pass_decisions,
)


def _candidates() -> list[dict[str, str]]:
    return [
        {
            "id": "obs-001",
            "source": "dim:note",
            "content": "候选记录正文",
            "first_reason": "第一遍标记原因",
        },
        {
            "id": "obs-002",
            "source": "dim:calendar",
            "content": "另一条候选记录",
            "first_reason": "另一个第一遍原因",
        },
    ]


def _decisions() -> list[dict[str, str]]:
    return [
        {"id": "obs-001", "action": "confirm", "reason": "二次审核确认"},
        {"id": "obs-002", "action": "cancel", "reason": "保留有效记录"},
    ]


def test_valid_decisions_are_normalized_to_candidate_order() -> None:
    candidates = _candidates()
    decisions = list(reversed(_decisions()))

    result = validate_second_pass_decisions(candidates, decisions)

    assert result["validated"] is True
    assert result["candidate_ids"] == ["obs-001", "obs-002"]
    assert [item["id"] for item in result["decisions"]] == [
        "obs-001",
        "obs-002",
    ]
    assert len(result["candidate_manifest_sha256"]) == 64
    assert len(result["decision_set_sha256"]) == 64
    assert result["candidate_manifest"][0]["first_reason"] == "第一遍标记原因"


def test_manifest_hash_includes_first_pass_reason() -> None:
    candidates = _candidates()
    first = validate_second_pass_decisions(candidates, _decisions())
    changed = _candidates()
    changed[0]["first_reason"] = "被替换的第一遍理由"
    second = validate_second_pass_decisions(changed, _decisions())

    assert first["candidate_manifest_sha256"] != second["candidate_manifest_sha256"]


def test_duplicate_candidate_ids_fail_closed() -> None:
    candidates = _candidates()
    candidates[1]["id"] = candidates[0]["id"]

    with pytest.raises(ValueError, match="duplicate second-pass candidate id"):
        validate_second_pass_decisions(candidates, _decisions())


def test_unknown_decision_id_fails_closed() -> None:
    decisions = _decisions()
    decisions[0]["id"] = "not-submitted"

    with pytest.raises(ValueError, match="unknown second-pass decision id"):
        validate_second_pass_decisions(_candidates(), decisions)


def test_duplicate_decision_id_fails_closed() -> None:
    decisions = _decisions()
    decisions[1]["id"] = decisions[0]["id"]

    with pytest.raises(ValueError, match="duplicate second-pass decision id"):
        validate_second_pass_decisions(_candidates(), decisions)


def test_missing_decision_fails_closed() -> None:
    with pytest.raises(ValueError, match="decision count must exactly match"):
        validate_second_pass_decisions(_candidates(), _decisions()[:1])


def test_extra_decision_fails_closed() -> None:
    decisions = _decisions() + [
        {"id": "obs-003", "action": "cancel", "reason": "extra"}
    ]

    with pytest.raises(ValueError, match="decision count must exactly match"):
        validate_second_pass_decisions(_candidates(), decisions)


@pytest.mark.parametrize("action", ["delete", "DROP", "", None, True, 1])
def test_invalid_action_types_and_values_fail_closed(action) -> None:
    decisions = _decisions()
    decisions[0]["action"] = action  # type: ignore[assignment]

    with pytest.raises(ValueError, match="invalid second-pass action"):
        validate_second_pass_decisions(_candidates(), decisions)


@pytest.mark.parametrize("reason", ["", "   ", "x" * 201, None, 17])
def test_invalid_reason_fails_closed(reason) -> None:
    decisions = _decisions()
    decisions[0]["reason"] = reason  # type: ignore[assignment]

    with pytest.raises(ValueError, match="reason"):
        validate_second_pass_decisions(_candidates(), decisions)


def test_unknown_decision_fields_fail_closed() -> None:
    decisions = _decisions()
    decisions[0]["confidence"] = 1.0  # type: ignore[typeddict-item]

    with pytest.raises(ValueError, match="exactly id, action, and reason"):
        validate_second_pass_decisions(_candidates(), decisions)


def test_candidate_manifest_requires_exact_fields_and_normalized_ids() -> None:
    candidates = _candidates()
    candidates[0]["id"] = " obs-001 "

    with pytest.raises(ValueError, match="normalized nonblank string"):
        validate_second_pass_decisions(candidates, _decisions())

    candidates = _candidates()
    candidates[0]["unreviewed_hint"] = "extra prompt injection"

    with pytest.raises(ValueError, match="exactly id, source, content, and first_reason"):
        validate_second_pass_decisions(candidates, _decisions())


def test_empty_candidate_set_has_a_valid_empty_decision_manifest() -> None:
    result = validate_second_pass_decisions([], [])

    assert result["validated"] is True
    assert result["candidate_ids"] == []
    assert result["decisions"] == []



def _source_records() -> list[dict[str, str]]:
    return [
        {"id": "src-001", "dim": "dim:note", "text": "第一条纯噪声"},
        {"id": "src-002", "dim": "dim:calendar", "text": "第二条重要事件"},
        {"id": "src-003", "dim": "dim:chat", "text": "第三条社交邀约"},
    ]


def test_first_pass_accepts_original_schema_and_builds_only_drop_candidates() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "reason": "重复噪声"},
        {"id": "src-002", "decision": "keep", "reason": "重要事件"},
        {"id": "src-003", "decision": "keep", "reason": "真实社交"},
    ]

    result = validate_first_pass_decisions(_source_records(), decisions)

    assert result["validated"] is True
    assert result["candidate_ids"] == ["src-001"]
    assert result["drop_candidates"] == [{
        "id": "src-001",
        "source": "dim:note",
        "content": "第一条纯噪声",
        "first_reason": "重复噪声",
    }]


def test_first_pass_accepts_tag_schema_and_normalizes_relevance() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "relevance": "media", "reason": "广告"},
        {"id": "src-002", "decision": "keep", "relevance": "user", "reason": "日历节点"},
        {"id": "src-003", "decision": "keep", "relevance": "other", "reason": "社交邀请"},
    ]

    result = validate_first_pass_decisions(_source_records(), decisions)

    assert result["validated"] is True
    assert result["decisions"][0]["relevance"] == "media"
    assert result["candidate_ids"] == ["src-001"]
    assert result["drop_candidates"][0]["first_reason"] == "广告"


def test_first_pass_duplicate_source_ids_fail_closed() -> None:
    records = _source_records()
    records[1]["id"] = records[0]["id"]

    with pytest.raises(ValueError, match="duplicate source record id"):
        validate_first_pass_decisions(records, [])


def test_first_pass_unknown_decision_id_fails_closed() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "reason": "noise"},
        {"id": "src-002", "decision": "keep", "reason": "event"},
        {"id": "other", "decision": "keep", "reason": "unknown"},
    ]

    with pytest.raises(ValueError, match="unknown first-pass record id"):
        validate_first_pass_decisions(_source_records(), decisions)


def test_first_pass_duplicate_decision_id_fails_closed() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "reason": "noise"},
        {"id": "src-001", "decision": "keep", "reason": "duplicate"},
        {"id": "src-003", "decision": "keep", "reason": "social"},
    ]

    with pytest.raises(ValueError, match="duplicate first-pass record id"):
        validate_first_pass_decisions(_source_records(), decisions)


def test_first_pass_missing_decision_fails_closed() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "reason": "noise"},
        {"id": "src-002", "decision": "keep", "reason": "event"},
    ]

    with pytest.raises(ValueError, match="decision count must exactly match"):
        validate_first_pass_decisions(_source_records(), decisions)


@pytest.mark.parametrize("action", ["delete", "DROP", "", None, True, 1])
def test_first_pass_invalid_action_fails_closed(action) -> None:
    decisions = [
        {"id": "src-001", "decision": action, "reason": "noise"},
        {"id": "src-002", "decision": "keep", "reason": "event"},
        {"id": "src-003", "decision": "keep", "reason": "social"},
    ]

    with pytest.raises(ValueError, match="invalid first-pass action"):
        validate_first_pass_decisions(_source_records(), decisions)


@pytest.mark.parametrize("relevance", ["private", "MEDIA", "", None, 1])
def test_first_pass_invalid_relevance_fails_closed(relevance) -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "relevance": relevance, "reason": "noise"},
        {"id": "src-002", "decision": "keep", "relevance": "user", "reason": "event"},
        {"id": "src-003", "decision": "keep", "relevance": "other", "reason": "social"},
    ]

    with pytest.raises(ValueError, match="invalid first-pass relevance"):
        validate_first_pass_decisions(_source_records(), decisions)


def test_first_pass_unknown_fields_fail_closed() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "reason": "noise", "confidence": 1},
        {"id": "src-002", "decision": "keep", "reason": "event"},
        {"id": "src-003", "decision": "keep", "reason": "social"},
    ]

    with pytest.raises(ValueError, match="unsupported schema"):
        validate_first_pass_decisions(_source_records(), decisions)


def test_first_pass_reason_must_be_bounded_and_nonblank() -> None:
    decisions = [
        {"id": "src-001", "decision": "drop", "reason": " "},
        {"id": "src-002", "decision": "keep", "reason": "event"},
        {"id": "src-003", "decision": "keep", "reason": "social"},
    ]

    with pytest.raises(ValueError, match="reason must contain"):
        validate_first_pass_decisions(_source_records(), decisions)


def test_first_pass_empty_records_and_empty_decisions_are_valid() -> None:
    result = validate_first_pass_decisions([], [])

    assert result["validated"] is True
    assert result["decisions"] == []
    assert result["drop_candidates"] == []
