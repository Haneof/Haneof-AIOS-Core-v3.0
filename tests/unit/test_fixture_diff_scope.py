from __future__ import annotations

import pytest

from tools.governance.check_fixture_diff_scope import violations


def test_non_fixture_core_change_is_outside_fixture_only_guard():
    assert violations(
        ["src/aios_core/runtime/example.py", "governance/AIOS_SINGLE_WINDOW_TASK_BOARD.md"],
        "reviews/internal_habitation/c15-rcc/v1/",
        ["src/aios_core/"],
    ) == []


def test_c15_fixture_plus_core_change_is_rejected():
    assert violations(
        ["reviews/internal_habitation/c15-rcc/v1/fixture/sealed_fixture.json", "src/aios_core/runtime/example.py"],
        "reviews/internal_habitation/c15-rcc/v1/",
        ["src/aios_core/"],
    ) == ["src/aios_core/runtime/example.py"]


def test_c14_fixture_plus_core_and_frozen_v2_are_rejected():
    assert violations(
        [
            "reviews/internal_habitation/c14-resident/semantic-repair-v1/fixture/sealed_fixture.json",
            "src/aios_core/runtime/example.py",
            "reviews/internal_habitation/c14-resident/v2/runs/resident-a.json",
        ],
        "reviews/internal_habitation/c14-resident/semantic-repair-v1/",
        ["src/aios_core/", "reviews/internal_habitation/c14-resident/v2/"],
    ) == [
        "src/aios_core/runtime/example.py",
        "reviews/internal_habitation/c14-resident/v2/runs/resident-a.json",
    ]


def test_fixture_only_change_is_allowed():
    assert violations(
        ["reviews/internal_habitation/c15-rcc/v1/fixture/sealed_fixture.json"],
        "reviews/internal_habitation/c15-rcc/v1/",
        ["src/aios_core/"],
    ) == []


@pytest.mark.parametrize("paths", [[], [""]])
def test_empty_or_malformed_input_fails_closed(paths):
    with pytest.raises(ValueError):
        violations(paths, "reviews/internal_habitation/c15-rcc/v1/", ["src/aios_core/"])
