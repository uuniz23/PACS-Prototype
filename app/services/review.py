"""검토 상태 변경과 이력 조회 서비스 (design.md 5절 전이표, 6절 권한표).

화면(`app/pages/review.py`, `app/pages/history.py`)은 Repo를 직접 부르지 않고 이 함수들을 부른다.

상태 변경(`change_case_status`)은 항상 이 순서로 처리한다.
    1. 케이스를 읽는다. 없으면 ReviewError.
    2. `require()`로 권한을 검사한다(동작마다 필요한 권한은 `ACTION_PERMISSIONS`).
    3. 상태 규칙(`core.state_machine.check_transition`)으로 전이와 조건을 검사한다.
    4. `repo.change_status()`로 저장한다. `expected_status`에 1에서 읽은 상태를 넘겨,
       그사이 다른 사람이 상태를 바꿨으면 저장하지 않고 ReviewConflictError를 낸다.

- 완료할 때 판정은 따로 받지 않는다. 최신 리포트 판정(`report.latest_report_verdict`)을 케이스 판정으로 저장한다.
  리포트가 없거나, 판정이 판단 보류·미정이면 완료할 수 없다(검사는 `check_transition`).
- 재열기해도 판정은 지우지 않는다. 다음 완료 때 그때의 최신 리포트 판정으로 덮어쓰고, 이전 판정은 history에 남아 있다.
- 재제출 메모는 메모 서비스(`notes.save_resubmit_note`, 종류 resubmit)로 먼저 저장하고 상태를 바꾼다.
  같은 메모를 history의 사유(reason)에도 남겨 이력 화면에서 바로 보이게 한다.
- 이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.state_machine import (
    ASSIGN,
    COMPLETE,
    REOPEN,
    REQUEST_REVISION,
    RESUBMIT,
    START_REVIEW,
    available_actions,
    check_transition,
)
from app.services.cases import CaseError, get_visible_case
from app.services.notes import NoteError, save_resubmit_note
from app.services.permissions import (
    CASE_ASSIGN,
    CASE_REOPEN,
    STATUS_CHANGE,
    STATUS_RESUBMIT,
    REVIEWER,
    can,
    require,
    uid_of,
)
from app.services.repo import CaseRecord, ConflictError, HistoryRecord, NotFoundError, Repo
from app.services.report import latest_report_verdict

# 동작마다 필요한 권한(design.md 6절)
ACTION_PERMISSIONS = {
    ASSIGN: CASE_ASSIGN,  # 관리자만
    START_REVIEW: STATUS_CHANGE,  # 관리자, 그 케이스의 담당 검토자
    COMPLETE: STATUS_CHANGE,
    REQUEST_REVISION: STATUS_CHANGE,
    RESUBMIT: STATUS_RESUBMIT,  # 관리자, 보완 필요인 본인 등록 케이스의 등록자
    REOPEN: CASE_REOPEN,  # 관리자만
}

CONFLICT_MESSAGE = "다른 사용자가 먼저 상태를 바꿨습니다. 새로고침해 주세요."
HISTORY_PAGE_SIZE = 20  # 이력 화면에서 처음 보여 줄 개수("더 보기"를 누를 때마다 이만큼 더)


class ReviewError(Exception):
    """상태 변경·이력 조회가 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class ReviewConflictError(ReviewError):
    """다른 사용자가 먼저 상태를 바꿔 저장하지 않았다."""

    def __init__(self, message: str = CONFLICT_MESSAGE):
        super().__init__(message)


def _read_case(repo: Repo, case_id: str) -> CaseRecord:
    case = repo.get_case(case_id.strip()) if isinstance(case_id, str) and case_id.strip() else None
    if case is None:
        raise ReviewError("케이스를 찾을 수 없습니다.")
    return case


def _clean(text: str | None) -> str | None:
    return text.strip() if isinstance(text, str) and text.strip() else None


def allowed_actions(actor: Any, case: CaseRecord) -> list[str]:
    """이 사용자가 지금 이 케이스에 할 수 있는 동작(화면 버튼용). 상태 규칙과 권한을 모두 만족하는 것만."""
    return [a for a in available_actions(case.status) if can(actor, ACTION_PERMISSIONS[a], case)]


def change_case_status(
    repo: Repo,
    actor: Any,
    case_id: str,
    action: str,
    *,
    assignee_uid: str | None = None,
    reason: str | None = None,
    note: str | None = None,
) -> CaseRecord:
    """케이스 상태를 바꾸고 바뀐 케이스를 돌려준다.

    동작별 입력: 담당 배정 `assignee_uid`, 보완 요청·재열기 `reason`, 재제출 `note`.
    완료는 입력이 없다. 최신 리포트 판정을 읽어 케이스 판정으로 저장한다.
    거부: 권한 없음 PermissionDenied, 전이표에 없거나 조건 미충족 TransitionError,
    케이스 없음·담당자가 검토자가 아님 ReviewError, 다른 사람이 먼저 바꿈 ReviewConflictError.
    """
    if action not in ACTION_PERMISSIONS:
        raise ReviewError(f"알 수 없는 동작입니다: {action}")
    case = _read_case(repo, case_id)
    require(actor, ACTION_PERMISSIONS[action], case)

    reason, note = _clean(reason), _clean(note)
    assignee_uid = _clean(assignee_uid)
    image_count = 0
    if action == ASSIGN:
        image_count = len(repo.list_images(case.case_id))
    report_verdict = latest_report_verdict(repo, case.case_id) if action == COMPLETE else None
    to_status = check_transition(
        case.status,
        action,
        assignee_uid=assignee_uid,
        image_count=image_count,
        reason=reason,
        note=note,
        verdict=report_verdict,
        report_written=report_verdict is not None,
    )
    if action == ASSIGN:
        user = repo.get_user(assignee_uid)
        if user is None or user.role != REVIEWER:
            raise ReviewError("검토자 역할인 사용자만 담당자로 지정할 수 있습니다.")

    actor_uid = uid_of(actor)
    if action == RESUBMIT:
        # 메모를 먼저 남긴다. 메모 저장 뒤 상태 저장이 충돌로 실패하면 메모만 남을 수 있다
        # (같은 내용으로 다시 재제출하면 된다). 상태와 history는 change_status가 함께 저장한다.
        try:
            save_resubmit_note(repo, actor, case.case_id, note)
        except NoteError as err:  # 길이 초과 등
            raise ReviewError(err.message) from err
        reason = note

    try:
        return repo.change_status(
            case.case_id,
            to_status=to_status,
            actor_uid=actor_uid,
            event=action,
            reason=reason if action in (REQUEST_REVISION, REOPEN, RESUBMIT) else None,
            assignee_uid=assignee_uid if action == ASSIGN else None,
            expected_status=case.status,
            verdict=report_verdict if action == COMPLETE else None,
        )
    except ConflictError as err:
        raise ReviewConflictError() from err
    except NotFoundError as err:
        raise ReviewError("케이스를 찾을 수 없습니다.") from err


@dataclass(frozen=True)
class HistoryPage:
    """이력 화면에 보여 줄 기록. `entries`는 시간 오름차순이고 전체 중 최근 것만 담는다."""

    entries: list[HistoryRecord]
    total: int  # 이 케이스의 전체 기록 수
    emails: dict[str, str]  # 실행자 uid -> email (사용자 문서가 없으면 빠진다)

    @property
    def has_more(self) -> bool:
        return self.total > len(self.entries)


def case_history(repo: Repo, actor: Any, case_id: str, *, limit: int = HISTORY_PAGE_SIZE) -> HistoryPage:
    """케이스의 상태 이력(시간 오름차순, 최근 `limit`건). 케이스를 볼 권한이 없으면 PermissionDenied.

    볼 수 있는 기준은 목록 조회와 같다(관리자 전체, 검토자 내 담당, 등록자 내가 등록한 것).
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ReviewError("limit은 1 이상의 정수여야 합니다.")
    try:
        case = get_visible_case(repo, actor, case_id)
    except CaseError as err:  # 화면이 ReviewError 한 종류만 받게 바꾼다
        raise ReviewError(err.message) from err
    entries = repo.list_history(case.case_id)
    shown = entries[-limit:]
    emails = {}
    for uid in sorted({h.actor_uid for h in shown}):
        user = repo.get_user(uid)
        if user is not None:
            emails[uid] = user.email
    return HistoryPage(entries=shown, total=len(entries), emails=emails)
