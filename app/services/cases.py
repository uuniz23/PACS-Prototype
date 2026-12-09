"""케이스 등록·목록·찾기 서비스.

화면(`app/pages/register.py`, `app/pages/case.py`)은 Repo를 직접 부르지 않고 이 함수들을 부른다.
모든 함수는 맨 앞에서 권한을 검사한다(design.md 6절). 화면에서 버튼을 숨기는 것은 편의일 뿐이다.
이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from typing import Any

from app.services.permissions import CASE_CREATE, CASE_VIEW, list_scope, require, uid_of
from app.services.repo import (
    DEFAULT_LIST_LIMIT,
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_RECEIVED,
    STATUSES,
    CaseRecord,
    Repo,
)

# 검사 구분: 저장은 영어 코드, 화면에는 한국어. RSNA 데이터는 흉부 X-ray이고 촬영 방향이 PA 또는 AP다.
EXAM_TYPES = {
    "chest_xray_pa": "흉부 X-ray (PA)",
    "chest_xray_ap": "흉부 X-ray (AP)",
}

STATUS_LABELS = {
    STATUS_RECEIVED: "접수",
    STATUS_ASSIGNED: "배정",
    STATUS_IN_REVIEW: "검토 중",
    STATUS_NEEDS_REVISION: "보완 필요",
    STATUS_COMPLETED: "완료",
}


class CaseError(Exception):
    """케이스 요청이 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def exam_label(exam_type: str) -> str:
    """검사 구분의 한국어 이름. 모르는 값(예전 데이터)은 그대로 보여 준다."""
    return EXAM_TYPES.get(exam_type, exam_type)


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def register_case(repo: Repo, actor: Any, *, exam_type: str | None) -> CaseRecord:
    """케이스를 등록한다(관리자·등록자). 최초 상태(접수)와 케이스 ID, 등록일은 Repo가 만든다.

    실제 환자 정보와 담당자는 받지 않는다. 담당자는 배정 단계(T11)에서 정한다.
    """
    require(actor, CASE_CREATE)
    exam_type = exam_type.strip() if isinstance(exam_type, str) else ""
    if not exam_type:
        raise CaseError("검사 구분을 선택해 주세요.")
    if exam_type not in EXAM_TYPES:
        raise CaseError(f"알 수 없는 검사 구분입니다: {exam_type}")
    uid = uid_of(actor)
    return repo.create_case(exam_type=exam_type, registrant_uid=uid, actor_uid=uid)


def list_visible_cases(
    repo: Repo,
    actor: Any,
    *,
    status: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
) -> list[CaseRecord]:
    """이 사용자가 볼 수 있는 케이스(최신 등록이 먼저, 최대 `limit`건).

    관리자는 전체, 검토자는 내 담당, 등록자는 내가 등록한 것만. 역할이 없으면 PermissionDenied.
    """
    scope = list_scope(actor)
    if status is not None and status not in STATUSES:
        raise CaseError(f"알 수 없는 상태입니다: {status}")
    return repo.list_cases(status=status, limit=limit, **scope)


def find_case(repo: Repo, actor: Any, case_id: str | None) -> CaseRecord | None:
    """케이스 ID로 한 건을 찾는다. 없으면 None, 있는데 볼 권한이 없으면 PermissionDenied."""
    list_scope(actor)  # 역할이 없으면 여기서 PermissionDenied
    case_id = case_id.strip() if isinstance(case_id, str) else ""
    if not case_id:
        raise CaseError("케이스 ID를 입력해 주세요.")
    case = repo.get_case(case_id)
    if case is None:
        return None
    require(actor, CASE_VIEW, case)
    return case


def get_visible_case(repo: Repo, actor: Any, case_id: str) -> CaseRecord:
    """화면에서 고른 케이스를 다시 읽는다. 없으면 CaseError, 볼 권한이 없으면 PermissionDenied."""
    case = find_case(repo, actor, case_id)
    if case is None:
        raise CaseError("케이스를 찾을 수 없습니다.")
    return case
