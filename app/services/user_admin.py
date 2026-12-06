"""역할 읽기와 역할 관리(지정·변경).

- 로그인 직후 `fetch_role()`로 users 문서의 역할을 읽어 세션에 둔다. 문서가 없으면 역할 없음(None)이다.
- 역할 관리 화면은 `change_role()`을 부른다. 관리자만 할 수 있고, 마지막 관리자가 관리자 권한을 잃는
  변경은 거부한다. 바꾼 기록(누가, 언제, 무엇에서 무엇으로)은 Repo가 role_history에 남긴다.
- 바뀐 역할은 그 사용자가 **다음에 로그인할 때** 반영된다(세션에 저장된 역할은 로그인할 때 한 번 읽기 때문).

이 파일은 streamlit을 import하지 않는다. Firebase Auth에서 이메일로 uid를 찾는 일(`lookup_uid_by_email`)만
firebase_admin을 함수 안에서 불러온다.
"""

from __future__ import annotations

from typing import Any, Callable

from app.services.permissions import ADMIN, ROLE_LABELS, USER_MANAGE, require, uid_of
from app.services.repo import Repo, UserRecord


class UserAdminError(Exception):
    """역할 관리에서 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class LastAdminError(UserAdminError):
    """마지막 관리자의 관리자 권한을 없애려 했다."""


class UserNotFoundError(UserAdminError):
    """그 이메일로 가입한 계정이 Firebase Authentication에 없다."""


def fetch_role(repo: Repo, uid: str) -> str | None:
    """users 문서의 역할. 문서가 없거나 알 수 없는 역할이면 None(= 아무 권한 없음)."""
    record = repo.get_user(uid)
    if record is None or record.role not in ROLE_LABELS:
        return None
    return record.role


def lookup_uid_by_email(email: str) -> str:
    """Firebase Authentication에서 이메일로 uid를 찾는다. 없으면 UserNotFoundError.

    firebase_admin 앱이 초기화되어 있어야 한다(`get_repo()`를 먼저 부르면 초기화된다).
    """
    from firebase_admin import auth as fb_auth

    try:
        return fb_auth.get_user_by_email(email).uid
    except fb_auth.UserNotFoundError as exc:
        raise UserNotFoundError(
            f"{email} 계정이 없습니다. Firebase 콘솔의 Authentication에서 계정을 먼저 만들어 주세요."
        ) from exc


def change_role(
    repo: Repo,
    actor: Any,
    *,
    email: str,
    role: str,
    lookup_uid: Callable[[str], str] = lookup_uid_by_email,
) -> UserRecord:
    """`email` 사용자의 역할을 `role`로 지정한다(처음 지정도 같은 함수). 관리자만 가능.

    `actor`는 지금 로그인한 사용자(uid, role)다. `lookup_uid`는 테스트에서 가짜를 넣으려는 용도다.
    """
    require(actor, USER_MANAGE)

    email = (email or "").strip()
    if not email:
        raise UserAdminError("이메일을 입력해 주세요.")
    if role not in ROLE_LABELS:
        raise UserAdminError(f"알 수 없는 역할입니다: {role!r}")

    uid = lookup_uid(email)
    current = repo.get_user(uid)
    if current is not None and current.role == ADMIN and role != ADMIN:
        ensure_not_last_admin(repo, uid)

    return repo.set_user_role(uid, email=email, role=role, actor_uid=uid_of(actor))


def ensure_not_last_admin(repo: Repo, uid: str) -> None:
    # 사용자 수가 적은 프로젝트라 목록 한 번(최대 100명)으로 센다.
    other_admins = [u for u in repo.list_users() if u.role == ADMIN and u.uid != uid]
    if not other_admins:
        raise LastAdminError("마지막 관리자의 역할은 바꿀 수 없습니다. 다른 사용자를 먼저 관리자로 지정해 주세요.")
