"""AI 분류 결과의 판정과 성능 지표 (순수 함수).

모델이 낸 폐렴 의심 점수(0~1)를 두 임계값으로 "의심 / 정상 / 보류"로 나누고,
RSNA 정답(Target 0/1)과 비교해 혼동행렬과 지표를 계산한다.

- streamlit, firebase_admin, torch를 import하지 않는다(design.md 2절). 모델 호출은 `app/ai/classifier.py`.
- 판정 규칙: 점수 ≥ 의심 기준 → 의심, 점수 < 정상 기준 → 정상, 그 사이 → 보류.
  임계값과 같은 점수는 "의심 기준 이상"이면 의심, "정상 기준과 같으면" 보류다.
- 정확도의 분모에는 보류도 포함한다(수업자료 12주차). 보류는 맞힌 것으로 세지 않는다.
- 정밀도·재현율은 의심/정상으로 판정한 것만 본다(보류 제외). 보류된 양성 수는 따로 돌려준다.
- 분모가 0이면 오류 대신 None("계산 불가")을 돌려준다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

SUSPECT = "suspect"  # 폐렴 의심
NORMAL = "normal"  # 정상
HOLD = "hold"  # 보류 (판단 유보)

JUDGMENTS = (SUSPECT, NORMAL, HOLD)
JUDGMENT_LABELS = {SUSPECT: "의심", NORMAL: "정상", HOLD: "보류"}

DEFAULT_SUSPECT_THRESHOLD = 0.55
DEFAULT_NORMAL_THRESHOLD = 0.25


class ClassificationError(ValueError):
    """판정·지표 계산에 잘못된 값이 들어왔다. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def _check_unit_interval(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ClassificationError(f"{name}은(는) 숫자여야 합니다: {value!r}")
    if not 0.0 <= value <= 1.0:
        raise ClassificationError(f"{name}은(는) 0~1 사이여야 합니다: {value!r}")
    return float(value)


def check_thresholds(suspect_threshold: float, normal_threshold: float) -> None:
    """두 임계값을 검사한다. 0~1 밖이거나 정상 기준이 의심 기준보다 크면 ClassificationError.

    두 값이 같으면 보류 구간이 없다(모든 점수가 의심 또는 정상).
    """
    s = _check_unit_interval(suspect_threshold, "의심 기준")
    n = _check_unit_interval(normal_threshold, "정상 기준")
    if n > s:
        raise ClassificationError(f"정상 기준({n})이 의심 기준({s})보다 클 수 없습니다.")


def judge(
    score: float,
    suspect_threshold: float = DEFAULT_SUSPECT_THRESHOLD,
    normal_threshold: float = DEFAULT_NORMAL_THRESHOLD,
) -> str:
    """점수 하나를 SUSPECT / NORMAL / HOLD 중 하나로 판정한다."""
    check_thresholds(suspect_threshold, normal_threshold)
    s = _check_unit_interval(score, "점수")
    if s >= suspect_threshold:
        return SUSPECT
    if s < normal_threshold:
        return NORMAL
    return HOLD


def judge_all(
    scores: Iterable[float],
    suspect_threshold: float = DEFAULT_SUSPECT_THRESHOLD,
    normal_threshold: float = DEFAULT_NORMAL_THRESHOLD,
) -> list[str]:
    return [judge(s, suspect_threshold, normal_threshold) for s in scores]


@dataclass(frozen=True)
class Metrics:
    """혼동행렬과 지표. 지표가 None이면 분모가 0이라 계산할 수 없다는 뜻이다."""

    tp: int  # 의심 & 정답 1
    fp: int  # 의심 & 정답 0
    tn: int  # 정상 & 정답 0
    fn: int  # 정상 & 정답 1
    hold_positive: int  # 보류 & 정답 1
    hold_negative: int  # 보류 & 정답 0
    accuracy: float | None  # (tp + tn) / 전체 (보류 포함)
    precision: float | None  # tp / (tp + fp)
    recall: float | None  # tp / (tp + fn) (보류 제외)
    hold_rate: float | None  # 보류 / 전체

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.tn + self.fn + self.hold_positive + self.hold_negative

    @property
    def holds(self) -> int:
        return self.hold_positive + self.hold_negative

    @property
    def detection_rate(self) -> float | None:
        """검출률(보류 포함): 정답 양성 중 의심으로 잡은 비율 = tp / (tp + fn + 양성 보류).

        재현율은 보류를 빼고 계산하므로, 보류가 많으면 실제보다 좋아 보인다. 이 값과 같이 본다.
        """
        return _ratio(self.tp, self.tp + self.fn + self.hold_positive)

    @property
    def specificity(self) -> float | None:
        """특이도(보류 제외): 정답 음성 중 정상으로 판정한 비율 = tn / (tn + fp)."""
        return _ratio(self.tn, self.tn + self.fp)

    @property
    def negative_suspect_rate(self) -> float | None:
        """음성 중 의심 비율(보류 포함): 정답 음성 중 의심으로 잘못 잡은 비율 = fp / (fp + tn + 음성 보류)."""
        return _ratio(self.fp, self.fp + self.tn + self.hold_negative)


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def evaluate(judgments: Sequence[str], targets: Sequence[int]) -> Metrics:
    """판정 목록과 정답 목록(같은 순서)을 비교한다. 개수가 다르거나 값이 잘못되면 ClassificationError."""
    if len(judgments) != len(targets):
        raise ClassificationError(f"판정({len(judgments)}개)과 정답({len(targets)}개)의 개수가 다릅니다.")
    counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0, "hold_positive": 0, "hold_negative": 0}
    for i, (j, t) in enumerate(zip(judgments, targets)):
        if j not in JUDGMENTS:
            raise ClassificationError(f"{i}번째 판정이 잘못되었습니다: {j!r}")
        if isinstance(t, bool) or t not in (0, 1):
            raise ClassificationError(f"{i}번째 정답은 0 또는 1이어야 합니다: {t!r}")
        if j == SUSPECT:
            counts["tp" if t == 1 else "fp"] += 1
        elif j == NORMAL:
            counts["fn" if t == 1 else "tn"] += 1
        else:
            counts["hold_positive" if t == 1 else "hold_negative"] += 1

    total = sum(counts.values())
    holds = counts["hold_positive"] + counts["hold_negative"]
    return Metrics(
        **counts,
        accuracy=_ratio(counts["tp"] + counts["tn"], total),
        precision=_ratio(counts["tp"], counts["tp"] + counts["fp"]),
        recall=_ratio(counts["tp"], counts["tp"] + counts["fn"]),
        hold_rate=_ratio(holds, total),
    )


def format_metric(value: float | None, digits: int = 3) -> str:
    """보고서·화면용 글자. None은 "계산 불가"."""
    return "계산 불가" if value is None else f"{value:.{digits}f}"
