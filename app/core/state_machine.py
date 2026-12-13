"""검토 상태 규칙 (design.md 5절 검토 상태 전이표).

    next_status(현재 상태, 동작)        전이표에 있으면 다음 상태, 없으면 TransitionError
    check_transition(현재 상태, 동작, 조건...)  전이표 + 조건(담당자, 영상 수, 사유, 메모, 판정, 리포트)까지 검사
    available_actions(현재 상태)        지금 상태에서 할 수 있는 동작(화면 버튼용)

- 이 파일은 "지금 상태에서 그 전이가 허용되는가"만 본다. "누가 할 수 있는가"는 permissions.py가 본다.
- 조건에 필요한 값(영상 수 등)은 인자로 받는다. 이 파일은 DB를 읽지 않는다.
- streamlit, firebase_admin을 import하지 않는다. 상태·판정 값은 Repo 약속(`app/services/repo.py`,
  firebase를 import하지 않는 파일)의 상수를 그대로 쓴다.
- 동작 이름은 영어로 저장하고(history의 `event`), 화면에는 `EVENT_LABELS`의 한국어를 보여 준다.
"""

from __future__ import annotations

from app.services.repo import (
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_RECEIVED,
    STATUSES,
    VERDICT_NORMAL,
    VERDICT_PNEUMONIA_SUSPECTED,
    VERDICTS,
)

# ---------------------------------------------------------------- 동작 이름 (history의 event)

REGISTER = "register"  # 케이스 등록. Repo의 create_case가 남긴다(이 파일의 전이표에는 없다).
ASSIGN = "assign"  # 담당자 배정
START_REVIEW = "start_review"  # 검토 시작
COMPLETE = "complete"  # 완료 처리
REQUEST_REVISION = "request_revision"  # 보완 요청
RESUBMIT = "resubmit"  # 재제출
REOPEN = "reopen"  # 재열기

ACTIONS = (ASSIGN, START_REVIEW, COMPLETE, REQUEST_REVISION, RESUBMIT, REOPEN)

EVENT_LABELS = {
    REGISTER: "케이스 등록",
    ASSIGN: "담당자 배정",
    START_REVIEW: "검토 시작",
    COMPLETE: "완료 처리",
    REQUEST_REVISION: "보완 요청",
    RESUBMIT: "재제출",
    REOPEN: "재열기",
}

VERDICT_LABELS = {
    VERDICT_NORMAL: "정상",
    VERDICT_PNEUMONIA_SUSPECTED: "폐렴 의심",
}

# ---------------------------------------------------------------- 전이표
# (현재 상태, 동작) -> 다음 상태. 여기에 없는 전이는 모두 거부한다.

TRANSITIONS: dict[tuple[str, str], str] = {
    (STATUS_RECEIVED, ASSIGN): STATUS_ASSIGNED,
    (STATUS_ASSIGNED, START_REVIEW): STATUS_IN_REVIEW,
    (STATUS_IN_REVIEW, COMPLETE): STATUS_COMPLETED,
    (STATUS_IN_REVIEW, REQUEST_REVISION): STATUS_NEEDS_REVISION,
    (STATUS_NEEDS_REVISION, RESUBMIT): STATUS_ASSIGNED,
    (STATUS_COMPLETED, REOPEN): STATUS_IN_REVIEW,
}

# 화면에 상태 이름을 쓰려고 둔다(cases.STATUS_LABELS와 같은 값. 이 파일은 services를 더 가져오지 않는다).
_STATUS_NAMES = {
    STATUS_RECEIVED: "접수",
    STATUS_ASSIGNED: "배정",
    STATUS_IN_REVIEW: "검토 중",
    STATUS_NEEDS_REVISION: "보완 필요",
    STATUS_COMPLETED: "완료",
}


class TransitionError(ValueError):
    """전이표에 없거나 조건이 빠져 거부했다. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def next_status(current: str, action: str) -> str:
    """전이표에 있으면 다음 상태. 알 수 없는 상태·동작이거나 표에 없는 전이면 TransitionError."""
    if current not in STATUSES:
        raise TransitionError(f"알 수 없는 상태입니다: {current!r}")
    if action not in ACTIONS:
        raise TransitionError(f"알 수 없는 동작입니다: {action!r}")
    try:
        return TRANSITIONS[(current, action)]
    except KeyError:
        raise TransitionError(
            f"'{_STATUS_NAMES[current]}' 상태에서는 '{EVENT_LABELS[action]}'을(를) 할 수 없습니다."
        ) from None


def available_actions(current: str) -> list[str]:
    """지금 상태에서 전이표상 할 수 있는 동작(ACTIONS 순서). 알 수 없는 상태면 빈 목록."""
    return [a for a in ACTIONS if (current, a) in TRANSITIONS]


def check_transition(
    current: str,
    action: str,
    *,
    assignee_uid: str | None = None,
    image_count: int = 0,
    reason: str | None = None,
    note: str | None = None,
    verdict: str | None = None,
    report_written: bool = False,
) -> str:
    """전이표와 동작별 조건을 검사하고 다음 상태를 돌려준다. 하나라도 어기면 TransitionError.

    조건(design.md 5절):
        담당자 배정  담당자(assignee_uid)가 정해졌고 영상(image_count)이 1장 이상
        완료 처리    검토자 판정(verdict)을 골랐고 리포트가 작성됨(report_written)
        보완 요청    사유(reason) 필수
        재제출      보완 내용 메모(note) 필수
        재열기      사유(reason) 필수
    해당 동작에 쓰지 않는 인자는 보지 않는다.
    """
    to_status = next_status(current, action)
    if action == ASSIGN:
        if not _has_text(assignee_uid):
            raise TransitionError("담당자를 골라 주세요.")
        if isinstance(image_count, bool) or not isinstance(image_count, int) or image_count < 1:
            raise TransitionError("영상이 1장 이상 있어야 담당자를 배정할 수 있습니다.")
    elif action == COMPLETE:
        if verdict not in VERDICTS:
            raise TransitionError("완료하려면 검토자 판정(정상 / 폐렴 의심)을 골라 주세요.")
        if report_written is not True:
            raise TransitionError("리포트를 작성해야 완료할 수 있습니다.")
    elif action in (REQUEST_REVISION, REOPEN):
        if not _has_text(reason):
            raise TransitionError(f"'{EVENT_LABELS[action]}'에는 사유를 적어야 합니다.")
    elif action == RESUBMIT:
        if not _has_text(note):
            raise TransitionError("재제출하려면 보완 내용 메모를 적어 주세요.")
    return to_status
