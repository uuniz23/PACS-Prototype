"""상태 규칙 테스트 (design.md 5절 검토 상태 전이표). 순수 함수라 DB 없이 돈다."""

from __future__ import annotations

import itertools

import pytest

from app.core import state_machine as sm
from app.core.state_machine import (
    ACTIONS,
    ASSIGN,
    COMPLETE,
    REOPEN,
    REQUEST_REVISION,
    RESUBMIT,
    START_REVIEW,
    TransitionError,
    available_actions,
    check_transition,
    next_status,
)
from app.services.cases import STATUS_LABELS
from app.services.repo import (
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_RECEIVED,
    STATUSES,
    VERDICT_NORMAL,
    VERDICT_SUSPECT,
    VERDICTS,
)

# design.md 5절 표를 그대로 옮긴 것: (현재 상태, 동작, 다음 상태)
TABLE = [
    (STATUS_RECEIVED, ASSIGN, STATUS_ASSIGNED),
    (STATUS_ASSIGNED, START_REVIEW, STATUS_IN_REVIEW),
    (STATUS_IN_REVIEW, COMPLETE, STATUS_COMPLETED),
    (STATUS_IN_REVIEW, REQUEST_REVISION, STATUS_NEEDS_REVISION),
    (STATUS_NEEDS_REVISION, RESUBMIT, STATUS_ASSIGNED),
    (STATUS_COMPLETED, REOPEN, STATUS_IN_REVIEW),
]
ALLOWED = {(cur, act) for cur, act, _ in TABLE}

# 조건을 모두 채운 입력(동작마다 필요한 것만 쓰인다)
FULL = dict(assignee_uid="rv1", image_count=1, reason="사유", note="보완 메모", verdict=VERDICT_NORMAL, report_written=True)


# ---------------------------------------------------------------- 이름·표


def test_동작_이름은_영어_상수이고_화면용_한국어가_있다():
    assert ACTIONS == ("assign", "start_review", "complete", "request_revision", "resubmit", "reopen")
    assert set(sm.EVENT_LABELS) == set(ACTIONS) | {sm.REGISTER}
    assert sm.REGISTER == "register"  # Repo의 create_case가 history에 남기는 이름과 같다


def test_판정_저장값과_한국어():
    assert VERDICTS == ("normal", "suspect")
    assert sm.VERDICT_LABELS == {VERDICT_NORMAL: "정상 소견", VERDICT_SUSPECT: "이상 소견 의심"}


def test_케이스_판정은_리포트_판정_중_완료할_수_있는_값이다():
    """케이스 판정은 최신 리포트 판정을 그대로 가져온다. 값과 한국어가 리포트와 어긋나면 안 된다."""
    from app.core.report import VERDICTS as REPORT_VERDICTS

    assert set(VERDICTS) <= set(REPORT_VERDICTS)
    assert set(REPORT_VERDICTS) - set(VERDICTS) == {"", "hold"}  # 미정·판단 보류는 완료할 수 없다
    assert all(sm.VERDICT_LABELS[v] == REPORT_VERDICTS[v] for v in VERDICTS)


def test_전이표가_design_md와_같다():
    assert sm.TRANSITIONS == {(cur, act): nxt for cur, act, nxt in TABLE}


def test_상태_이름이_케이스_화면과_같다():
    assert sm._STATUS_NAMES == STATUS_LABELS


# ---------------------------------------------------------------- next_status


@pytest.mark.parametrize("current, action, expected", TABLE)
def test_표에_있는_전이는_다음_상태를_돌려준다(current, action, expected):
    assert next_status(current, action) == expected
    assert check_transition(current, action, **FULL) == expected


NOT_ALLOWED = [(c, a) for c, a in itertools.product(STATUSES, ACTIONS) if (c, a) not in ALLOWED]


@pytest.mark.parametrize("current, action", NOT_ALLOWED)
def test_표에_없는_전이는_모두_거부(current, action):
    with pytest.raises(TransitionError) as err:
        next_status(current, action)
    assert "할 수 없습니다" in err.value.message
    with pytest.raises(TransitionError):
        check_transition(current, action, **FULL)


def test_표에_없는_전이_예시는_한국어로_이유를_알려준다():
    with pytest.raises(TransitionError, match="'접수' 상태에서는 '완료 처리'"):
        next_status(STATUS_RECEIVED, COMPLETE)
    with pytest.raises(TransitionError, match="'완료' 상태에서는 '담당자 배정'"):
        next_status(STATUS_COMPLETED, ASSIGN)


@pytest.mark.parametrize("current, action", [("보완 필요", RESUBMIT), (None, ASSIGN), (STATUS_RECEIVED, "register"),
                                              (STATUS_RECEIVED, "Assign"), (STATUS_RECEIVED, None)])
def test_알_수_없는_상태나_동작은_거부(current, action):
    with pytest.raises(TransitionError, match="알 수 없는"):
        next_status(current, action)


def test_TransitionError는_ValueError이고_message가_있다():
    err = TransitionError("x")
    assert isinstance(err, ValueError) and err.message == "x" and str(err) == "x"


# ---------------------------------------------------------------- available_actions


@pytest.mark.parametrize(
    "current, expected",
    [
        (STATUS_RECEIVED, [ASSIGN]),
        (STATUS_ASSIGNED, [START_REVIEW]),
        (STATUS_IN_REVIEW, [COMPLETE, REQUEST_REVISION]),
        (STATUS_NEEDS_REVISION, [RESUBMIT]),
        (STATUS_COMPLETED, [REOPEN]),
        ("unknown", []),
    ],
)
def test_현재_상태에서_할_수_있는_동작(current, expected):
    assert available_actions(current) == expected


# ---------------------------------------------------------------- 조건


@pytest.mark.parametrize("assignee", [None, "", "   ", 5])
def test_배정은_담당자가_있어야_한다(assignee):
    with pytest.raises(TransitionError, match="담당자"):
        check_transition(STATUS_RECEIVED, ASSIGN, assignee_uid=assignee, image_count=1)


@pytest.mark.parametrize("count", [0, -1, True, 1.0, None])
def test_배정은_영상이_1장_이상이어야_한다(count):
    with pytest.raises(TransitionError, match="영상이 1장 이상"):
        check_transition(STATUS_RECEIVED, ASSIGN, assignee_uid="rv1", image_count=count)


def test_배정_조건을_채우면_통과():
    assert check_transition(STATUS_RECEIVED, ASSIGN, assignee_uid="rv1", image_count=3) == STATUS_ASSIGNED


@pytest.mark.parametrize("verdict", [None, "", "hold", "정상", "NORMAL", "abnormal", "pneumonia_suspected"])
def test_완료는_리포트_판정이_정상이나_의심이어야_한다(verdict):
    with pytest.raises(TransitionError, match="리포트 판정이 '.*'이면 완료할 수 없습니다"):
        check_transition(STATUS_IN_REVIEW, COMPLETE, verdict=verdict, report_written=True)


@pytest.mark.parametrize("written", [False, None, 1])
def test_완료는_리포트가_작성되어야_한다(written):
    with pytest.raises(TransitionError, match="리포트"):
        check_transition(STATUS_IN_REVIEW, COMPLETE, verdict=VERDICT_NORMAL, report_written=written)


@pytest.mark.parametrize("verdict", VERDICTS)
def test_완료_조건을_채우면_통과(verdict):
    assert check_transition(STATUS_IN_REVIEW, COMPLETE, verdict=verdict, report_written=True) == STATUS_COMPLETED


@pytest.mark.parametrize("current, action", [(STATUS_IN_REVIEW, REQUEST_REVISION), (STATUS_COMPLETED, REOPEN)])
@pytest.mark.parametrize("reason", [None, "", "  \n "])
def test_보완요청과_재열기는_사유가_필수(current, action, reason):
    with pytest.raises(TransitionError, match="사유"):
        check_transition(current, action, reason=reason)


@pytest.mark.parametrize("note", [None, "", "   "])
def test_재제출은_보완_메모가_필수(note):
    with pytest.raises(TransitionError, match="보완 내용 메모"):
        check_transition(STATUS_NEEDS_REVISION, RESUBMIT, note=note)


def test_검토_시작은_조건이_없다():
    assert check_transition(STATUS_ASSIGNED, START_REVIEW) == STATUS_IN_REVIEW


def test_표에_없는_전이는_조건보다_먼저_거부한다():
    # 조건이 빠져 있어도 "이 상태에서는 할 수 없다"를 먼저 알려 준다.
    with pytest.raises(TransitionError, match="할 수 없습니다"):
        check_transition(STATUS_COMPLETED, REQUEST_REVISION)


def test_접수부터_완료_재열기까지_전이를_이어_간다():
    status = STATUS_RECEIVED
    for action in [ASSIGN, START_REVIEW, REQUEST_REVISION, RESUBMIT, START_REVIEW, COMPLETE, REOPEN, COMPLETE]:
        status = check_transition(status, action, **FULL)
    assert status == STATUS_COMPLETED
