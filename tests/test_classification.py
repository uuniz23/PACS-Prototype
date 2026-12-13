"""판정과 지표 테스트 (app/core/classification.py)."""

import math

import pytest

from app.core.classification import (
    HOLD,
    NORMAL,
    SUSPECT,
    ClassificationError,
    check_thresholds,
    evaluate,
    format_metric,
    judge,
    judge_all,
)


# ---------------------------------------------------------------- 판정


@pytest.mark.parametrize(
    "score,expected",
    [
        (0.0, NORMAL),
        (0.24, NORMAL),
        (0.25, HOLD),  # 정상 기준(0.25)과 같으면 보류
        (0.54, HOLD),
        (0.55, SUSPECT),  # 의심 기준(0.55)과 같으면 의심
        (1.0, SUSPECT),
    ],
)
def test_기본_임계값으로_판정(score, expected):
    assert judge(score) == expected


def test_임계값이_같으면_보류가_없다():
    assert judge_all([0.39, 0.4, 0.41], 0.4, 0.4) == [NORMAL, SUSPECT, SUSPECT]


@pytest.mark.parametrize("s,n", [(1.1, 0.3), (0.5, -0.1), (0.3, 0.5), (math.nan, 0.3), (True, 0.3), ("0.5", 0.3)])
def test_잘못된_임계값은_거부(s, n):
    with pytest.raises(ClassificationError):
        check_thresholds(s, n)
    with pytest.raises(ClassificationError):
        judge(0.5, s, n)


@pytest.mark.parametrize("score", [-0.01, 1.01, math.nan, math.inf, None, "0.5", False])
def test_잘못된_점수는_거부(score):
    with pytest.raises(ClassificationError):
        judge(score)


# ---------------------------------------------------------------- 지표


def test_혼동행렬과_지표():
    judgments = [SUSPECT, SUSPECT, SUSPECT, NORMAL, NORMAL, NORMAL, HOLD, HOLD]
    targets = [1, 1, 0, 0, 0, 1, 1, 0]
    m = evaluate(judgments, targets)
    assert (m.tp, m.fp, m.tn, m.fn, m.hold_positive, m.hold_negative) == (2, 1, 2, 1, 1, 1)
    assert m.total == 8 and m.holds == 2
    assert m.accuracy == pytest.approx(4 / 8)  # 보류도 분모에 들어간다
    assert m.precision == pytest.approx(2 / 3)
    assert m.recall == pytest.approx(2 / 3)  # 보류 제외
    assert m.hold_rate == pytest.approx(2 / 8)
    assert m.detection_rate == pytest.approx(2 / 4)  # 양성 4명(tp 2, fn 1, 보류 1) 중 의심 2
    assert m.specificity == pytest.approx(2 / 3)  # 음성 중 보류 제외(tn 2, fp 1)
    assert m.negative_suspect_rate == pytest.approx(1 / 4)  # 음성 4명 중 의심 1


def test_평가_보고서_숫자로_추가_지표를_확인한다():
    # reports/ai_eval의 결과: 양성 49 (의심 43, 정상 3, 보류 3), 음성 50 (의심 19, 정상 27, 보류 4)
    judgments = [SUSPECT] * 43 + [NORMAL] * 3 + [HOLD] * 3 + [SUSPECT] * 19 + [NORMAL] * 27 + [HOLD] * 4
    targets = [1] * 49 + [0] * 50
    m = evaluate(judgments, targets)
    assert round(m.recall, 3) == 0.935 and round(m.detection_rate, 3) == 0.878
    assert round(m.specificity, 3) == 0.587 and round(m.negative_suspect_rate, 3) == 0.38


def test_양성이나_음성이_없으면_추가_지표는_계산_불가():
    assert evaluate([SUSPECT], [0]).detection_rate is None
    assert evaluate([SUSPECT], [1]).specificity is None
    assert evaluate([SUSPECT], [1]).negative_suspect_rate is None


def test_빈_입력은_모두_계산_불가():
    m = evaluate([], [])
    assert m.total == 0
    assert (m.accuracy, m.precision, m.recall, m.hold_rate) == (None, None, None, None)


def test_보류만_있으면_정확도_0이고_정밀도_재현율은_계산_불가():
    m = evaluate([HOLD, HOLD, HOLD], [1, 0, 1])
    assert m.accuracy == 0.0
    assert m.precision is None and m.recall is None
    assert m.hold_rate == 1.0
    assert (m.hold_positive, m.hold_negative) == (2, 1)


def test_의심_판정이_없으면_정밀도는_계산_불가():
    m = evaluate([NORMAL, NORMAL], [1, 0])
    assert m.precision is None
    assert m.recall == 0.0


def test_개수가_다르면_거부():
    with pytest.raises(ClassificationError, match="개수"):
        evaluate([SUSPECT, NORMAL], [1])


@pytest.mark.parametrize("judgments,targets", [(["maybe"], [1]), ([SUSPECT], [2]), ([SUSPECT], [True]), ([SUSPECT], [None])])
def test_잘못된_판정이나_정답은_거부(judgments, targets):
    with pytest.raises(ClassificationError):
        evaluate(judgments, targets)


def test_점수에서_지표까지():
    scores = [0.9, 0.7, 0.4, 0.2, 0.1, 0.55]
    targets = [1, 1, 1, 0, 0, 0]
    m = evaluate(judge_all(scores), targets)
    assert (m.tp, m.fp, m.tn, m.fn, m.hold_positive, m.hold_negative) == (2, 1, 2, 0, 1, 0)


def test_format_metric():
    assert format_metric(None) == "계산 불가"
    assert format_metric(0.66666) == "0.667"
    assert format_metric(0.5, digits=1) == "0.5"


def test_기본_임계값은_951장_평가로_정한_값이다():
    """바꾸려면 reports/ai_eval/large/threshold_choice.md와 README "AI 모델" 표를 함께 고친다."""
    from app.core.classification import DEFAULT_NORMAL_THRESHOLD, DEFAULT_SUSPECT_THRESHOLD

    assert (DEFAULT_SUSPECT_THRESHOLD, DEFAULT_NORMAL_THRESHOLD) == (0.55, 0.25)
