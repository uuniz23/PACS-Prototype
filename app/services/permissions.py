"""권한 규칙: 누가 어떤 동작을 할 수 있는가 (design.md 6절 역할별 권한표).

    can(user, action, case)      할 수 있으면 True, 아니면 False
    require(user, action, case)  할 수 없으면 PermissionDenied

- 서비스 함수는 맨 앞에서 `require()`를 부른다. 화면에서 버튼을 숨기는 것(`can()`)은 편의일 뿐이고,
  최종 검사는 항상 서비스 함수에서 한다. Admin SDK는 Firestore 보안 규칙을 거치지 않기 때문이다.
- 이 파일은 순수 함수만 있다. streamlit, firebase_admin을 import하지 않으므로 키 없이 테스트한다.
- `user`와 `case`는 dict로 줘도 되고 레코드(속성이 있는 객체)로 줘도 된다.
    user: uid, role          (role이 없거나 알 수 없는 값이면 모든 동작이 불가)
    case: assignee_uid, registrant_uid, status
- 이 파일은 "누가"만 본다. "지금 상태에서 그 전이가 허용되는가"는 상태 규칙(state_machine)이 본다.
  단, 등록자의 재제출은 권한표가 "보완 필요 케이스의 재제출만 가능"이라고 정하므로 상태도 같이 본다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.repo import STATUS_NEEDS_REVISION

# ---------------------------------------------------------------- 역할

ADMIN = "admin"  # 관리자
REVIEWER = "reviewer"  # 검토자
UPLOADER = "uploader"  # 등록자

ROLE_LABELS = {ADMIN: "관리자", REVIEWER: "검토자", UPLOADER: "등록자"}

# ---------------------------------------------------------------- 동작 이름
# 저장·코드에서는 영어 이름을 쓰고, 화면에는 ACTION_LABELS의 한국어를 보여 준다.

CASE_CREATE = "case.create"  # 케이스 등록
CASE_VIEW = "case.view"  # 케이스 보기(목록·상세·이력)
IMAGE_UPLOAD = "image.upload"  # 영상 업로드
RUN_EXECUTE = "run.execute"  # 영상 처리 실행
AI_INFER = "ai.infer"  # AI 추론 실행 (처리 실행과 같은 권한)
ANNOTATION_EDIT = "annotation.edit"  # 박스 추가·수정·삭제
STATUS_CHANGE = "status.change"  # 검토 시작·완료·보완 요청
STATUS_RESUBMIT = "status.resubmit"  # 보완 필요 → 재제출
NOTE_WRITE = "note.write"  # 메모 작성
CASE_ASSIGN = "case.assign"  # 담당 배정
CASE_REOPEN = "case.reopen"  # 재열기
USER_MANAGE = "user.manage"  # 역할 지정·변경
CASE_DELETE = "case.delete"  # 케이스 삭제(딸린 영상·기록 모두). 관리자만
IMAGE_RECHECK = "image.recheck"  # 등록 영상 자동 점검을 다시 실행(점검 기능 전에 올린 영상 포함). 관리자만

ACTION_LABELS = {
    CASE_CREATE: "케이스 등록",
    CASE_VIEW: "케이스 보기",
    IMAGE_UPLOAD: "영상 업로드",
    RUN_EXECUTE: "처리 실행",
    AI_INFER: "AI 추론 실행",
    ANNOTATION_EDIT: "박스 추가·수정",
    STATUS_CHANGE: "상태 변경",
    STATUS_RESUBMIT: "재제출",
    NOTE_WRITE: "메모 작성",
    CASE_ASSIGN: "담당 배정",
    CASE_REOPEN: "재열기",
    USER_MANAGE: "역할 지정",
    CASE_DELETE: "케이스 삭제",
    IMAGE_RECHECK: "영상 다시 점검",
}

# 케이스 없이 판단하는 동작. 나머지는 모두 케이스가 있어야 하고, 케이스가 없으면 불가로 본다.
# CASE_VIEW는 둘 다 된다: 케이스 없이 부르면 "목록 화면을 열 수 있나"(범위는 list_scope)를 뜻한다.
_NO_CASE_ACTIONS = {CASE_CREATE, USER_MANAGE, CASE_DELETE, IMAGE_RECHECK}  # 케이스 삭제는 관리자만이라 케이스 없이도 판단한다

# 역할별 규칙. 관리자는 모든 동작이 가능하므로 표에 없다.
#   "always"     케이스와 상관없이 가능
#   "assigned"   그 케이스의 담당자(assignee_uid)일 때만
#   "registered" 그 케이스를 등록한 사람(registrant_uid)일 때만
#   "revision"   그 케이스를 등록했고, 상태가 보완 필요일 때만
_RULES: dict[str, dict[str, str]] = {
    REVIEWER: {
        CASE_VIEW: "assigned",
        IMAGE_UPLOAD: "assigned",
        RUN_EXECUTE: "assigned",
        AI_INFER: "assigned",
        ANNOTATION_EDIT: "assigned",
        STATUS_CHANGE: "assigned",
        NOTE_WRITE: "assigned",
    },
    UPLOADER: {
        CASE_CREATE: "always",
        CASE_VIEW: "registered",
        IMAGE_UPLOAD: "registered",
        NOTE_WRITE: "registered",
        STATUS_RESUBMIT: "revision",
    },
}


class PermissionDenied(Exception):
    """권한이 없어 동작을 거부했다. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, action: str, message: str | None = None):
        self.action = action
        self.message = message or f"'{ACTION_LABELS.get(action, action)}' 권한이 없습니다."
        super().__init__(self.message)


# ---------------------------------------------------------------- 내부 도구


def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _check_action(action: str) -> None:
    if action not in ACTION_LABELS:
        # 오타 같은 프로그램 실수이므로 False로 넘어가지 않고 바로 알린다.
        raise ValueError(f"알 수 없는 동작입니다: {action!r}")


# ---------------------------------------------------------------- 공개 함수


def uid_of(user: Any) -> str | None:
    """사용자의 uid(dict든 레코드든)."""
    return _get(user, "uid")


def role_of(user: Any) -> str | None:
    """알려진 역할이면 그 값, 아니면(로그인 안 함, 역할 없음, 알 수 없는 값) None."""
    role = _get(user, "role")
    return role if role in ROLE_LABELS else None


def can(user: Any, action: str, case: Any = None) -> bool:
    """`user`가 `case`에 대해 `action`을 할 수 있으면 True."""
    _check_action(action)
    role = role_of(user)
    uid = _get(user, "uid")
    if role is None or not uid:
        return False

    if case is None and action not in _NO_CASE_ACTIONS and action != CASE_VIEW:
        return False

    if role == ADMIN:
        return True

    rule = _RULES[role].get(action)
    if rule is None:
        return False
    if rule == "always":
        return True
    if case is None:  # CASE_VIEW를 케이스 없이 부른 경우: 목록 화면은 열 수 있다
        return action == CASE_VIEW
    if rule == "assigned":
        return _get(case, "assignee_uid") == uid
    if rule == "registered":
        return _get(case, "registrant_uid") == uid
    if rule == "revision":
        return _get(case, "registrant_uid") == uid and _get(case, "status") == STATUS_NEEDS_REVISION
    raise AssertionError(f"알 수 없는 규칙: {rule!r}")  # _RULES를 잘못 고쳤을 때만 온다


def require(user: Any, action: str, case: Any = None) -> None:
    """할 수 없으면 `PermissionDenied`를 낸다. 서비스 함수의 맨 앞에서 부른다."""
    if not can(user, action, case):
        if role_of(user) is None:
            raise PermissionDenied(action, "역할이 지정되지 않아 이 기능을 쓸 수 없습니다. 관리자에게 문의해 주세요.")
        raise PermissionDenied(action)


def list_scope(user: Any) -> dict[str, str]:
    """케이스 목록에서 이 사용자가 볼 수 있는 범위. `repo.list_cases(**list_scope(user), ...)`처럼 쓴다.

    관리자는 전체({}), 검토자는 내 담당만, 등록자는 내가 등록한 것만. 역할이 없으면 PermissionDenied.
    """
    role = role_of(user)
    uid = _get(user, "uid")
    if role is None or not uid:
        raise PermissionDenied(CASE_VIEW, "역할이 지정되지 않아 케이스를 볼 수 없습니다. 관리자에게 문의해 주세요.")
    if role == ADMIN:
        return {}
    if role == REVIEWER:
        return {"assignee_uid": uid}
    return {"registrant_uid": uid}
