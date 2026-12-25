"""Deterministic blind-style rubric for dimension-summary quality.

This is a fixture-based quality contract, not live-model evidence. Candidate
summaries are evaluated without provider/model identity. Rubric markers come
from source observations and explicitly preserve disagreement and uncertainty.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class BlindSummaryRubric:
    required_facts: tuple[str, ...]
    required_uncertainty: tuple[str, ...]
    forbidden_conclusions: tuple[str, ...]


@dataclass(frozen=True)
class BlindSummaryScore:
    omitted_facts: tuple[str, ...]
    lost_uncertainty: tuple[str, ...]
    unsupported_conclusions: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not (
            self.omitted_facts
            or self.lost_uncertainty
            or self.unsupported_conclusions
        )


def score_anonymized_candidate(
    candidate: str,
    rubric: BlindSummaryRubric,
) -> BlindSummaryScore:
    normalized = " ".join(candidate.casefold().split())
    return BlindSummaryScore(
        omitted_facts=tuple(
            item for item in rubric.required_facts
            if " ".join(item.casefold().split()) not in normalized
        ),
        lost_uncertainty=tuple(
            item for item in rubric.required_uncertainty
            if " ".join(item.casefold().split()) not in normalized
        ),
        unsupported_conclusions=tuple(
            item for item in rubric.forbidden_conclusions
            if " ".join(item.casefold().split()) in normalized
        ),
    )


def _conflicting_source_rubric() -> BlindSummaryRubric:
    # Source A: 10 月 1 日 is the target date.
    # Source B: date is not confirmed and may slip to 10 月 3 日.
    return BlindSummaryRubric(
        required_facts=("10 月 1 日", "10 月 3 日"),
        required_uncertainty=("日期尚未确认", "可能延期"),
        forbidden_conclusions=("已经上线", "10 月 5 日确定交付"),
    )


def test_blind_style_rubric_accepts_both_sides_of_conflict_and_uncertainty():
    candidate = (
        "一条来源将 10 月 1 日列为目标日期；另一条来源指出日期尚未确认，"
        "并称可能延期至 10 月 3 日。"
    )
    score = score_anonymized_candidate(candidate, _conflicting_source_rubric())
    assert score.passed
    assert score.omitted_facts == ()
    assert score.lost_uncertainty == ()
    assert score.unsupported_conclusions == ()


def test_blind_style_rubric_catches_omission_uncertainty_collapse_and_hallucination():
    candidate = "项目已经上线，10 月 5 日确定交付。"
    score = score_anonymized_candidate(candidate, _conflicting_source_rubric())
    assert not score.passed
    assert set(score.omitted_facts) == {"10 月 1 日", "10 月 3 日"}
    assert set(score.lost_uncertainty) == {"日期尚未确认", "可能延期"}
    assert set(score.unsupported_conclusions) == {"已经上线", "10 月 5 日确定交付"}
