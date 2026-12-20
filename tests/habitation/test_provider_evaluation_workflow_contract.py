from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
RESIDENT_WORKFLOW = ROOT / ".github" / "workflows" / "p16-provider-habitation-manual.yml"
EVALUATOR_WORKFLOW = ROOT / ".github" / "workflows" / "p16-provider-evaluation-manual.yml"


def _input_block(workflow: str, input_name: str) -> str:
    match = re.search(
        rf"(?ms)^      {re.escape(input_name)}:\\n"
        rf"(?P<body>.*?)"
        rf"(?=^      [A-Za-z0-9_-]+:\\n|^jobs:)",
        workflow,
    )
    assert match is not None, f"workflow input {input_name!r} must exist"
    return match.group("body")


def _choice_options(workflow: str, input_name: str) -> set[str]:
    block = _input_block(workflow, input_name)
    match = re.search(
        r"(?m)^        options:\\n(?P<items>(?:^          - [^\\n]+\\n?)+)",
        block,
    )
    assert match is not None, f"workflow input {input_name!r} must expose choice options"
    return {
        line.removeprefix("          - ").strip()
        for line in match.group("items").splitlines()
    }


def _resident_manifests(workflow: str) -> set[str]:
    match = re.search(
        r"(?m)^      matrix:\\n        manifest:\\n(?P<items>(?:          - [^\\n]+\\n?)+)",
        workflow,
    )
    assert match is not None, "resident matrix must declare its manifest list"
    return {
        line.removeprefix("          - ").strip()
        for line in match.group("items").splitlines()
    }


def test_evaluator_can_select_every_resident_provider() -> None:
    resident = RESIDENT_WORKFLOW.read_text(encoding="utf-8")
    evaluator = EVALUATOR_WORKFLOW.read_text(encoding="utf-8")

    assert _choice_options(resident, "provider") == {
        "nvidia",
        "openai",
        "anthropic",
        "gemini",
    }
    assert _choice_options(evaluator, "resident_provider") == _choice_options(
        resident, "provider"
    )


def test_evaluator_exposes_every_resident_manifest() -> None:
    resident = RESIDENT_WORKFLOW.read_text(encoding="utf-8")
    evaluator = EVALUATOR_WORKFLOW.read_text(encoding="utf-8")

    assert _choice_options(evaluator, "manifest") == _resident_manifests(resident)


def test_evaluator_download_name_matches_resident_matrix_artifact() -> None:
    resident = RESIDENT_WORKFLOW.read_text(encoding="utf-8")
    evaluator = EVALUATOR_WORKFLOW.read_text(encoding="utf-8")

    assert (
        "name: p16-${{ inputs.provider }}-${{ github.run_id }}-${{ matrix.manifest }}"
        in resident
    )
    assert (
        "name: p16-${{ inputs.resident_provider }}-${{ inputs.resident_run_id }}-${{ inputs.manifest }}"
        in evaluator
    )
