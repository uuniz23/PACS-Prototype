"""역할 읽기와 역할 관리(지정·변경).

- 로그인 직후 `fetch_role()`로 users 문서의 역할을 읽어 세션에 둔다. 문서가 없으면 역할 없음(None)이다.
- 역할 관리 화면은 `change_role()`을 부른다. 관리자만 할 수 있고, 마지막 관리자가 관리자 권한을 잃는
  변경은 거부한다. 바꾼 기록(누가, 언제, 무엇에서 무엇으로)은 Repo가 role_history에 남긴다.
- 바뀐 역할은 그 사용자가 **다음에 로그인할 때** 반영된다(세션에 저장된 역할은 로그인할 때 한 번 읽기 때문).
- 그래서 역할 지정처럼 민감한 동작은 세션 값을 믿지 않고, 실행할 때 저장소에서 역할을 다시 읽어 검사한다
  (`require_fresh`). 로그인 중에 강등된 관리자가 세션에 남은 admin 값으로 권한을 되찾는 것을 막기 위해서다.

이 파일은 streamlit을 import하지 않는다. Firebase Auth에서 이메일로 uid를 찾는 일(`lookup_uid_by_email`)만
firebase_admin을 함수 안에서 불러온다.
"""

from __future__ import annotations

from typing import Any, Callable

from app.services.permissions import ADMIN, ROLE_LABELS, USER_MANAGE, PermissionDenied, can, require, role_of, uid_of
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


class RoleChangedError(PermissionDenied):
    """세션에 저장된 역할과 저장소의 역할이 달라(로그인 중에 역할이 바뀜) 동작을 거부했다.

    `current_role`은 저장소의 지금 역할(없으면 None)이다. 화면은 이 값으로 세션의 역할을 고친다.
    """

    def __init__(self, action: str, current_role: str | None):
        self.current_role = current_role
        label = ROLE_LABELS.get(current_role, "지정되지 않음")
        super().__init__(action, f"로그인한 뒤 역할이 바뀌었습니다(지금 역할: {label}). 다시 로그인해 주세요.")


def fetch_role(repo: Repo, uid: str) -> str | None:
    """users 문서의 역할. 문서가 없거나 알 수 없는 역할이면 None(= 아무 권한 없음)."""
    record = repo.get_user(uid)
    if record is None or record.role not in ROLE_LABELS:
        return None
    return record.role


def refresh_actor(repo: Repo, actor: Any) -> dict:
    """저장소에서 역할을 다시 읽은 현재 사용자 {"uid", "email", "role"}. 역할 문서가 없으면 role은 None."""
    uid = uid_of(actor)
    email = actor.get("email") if isinstance(actor, dict) else getattr(actor, "email", None)
    role = fetch_role(repo, uid) if uid else None
    return {"uid": uid, "email": email, "role": role}


def require_fresh(repo: Repo, actor: Any, action: str, case: Any = None) -> dict:
    """저장소의 역할로 권한을 검사한다. 통과하면 다시 읽은 사용자를 돌려준다.

    - 세션의 역할과 저장소의 역할이 다르고 그 때문에 막히면 RoleChangedError
    - 그 밖에 권한이 없으면 PermissionDenied
    역할 지정에 쓴다. 담당 배정·재열기 같은 다른 관리자 전용 동작에도 같은 방식으로 쓸 수 있다.
    """
    fresh = refresh_actor(repo, actor)
    if not can(fresh, action, case):
        if role_of(fresh) != role_of(actor):
            raise RoleChangedError(action, role_of(fresh))
        require(fresh, action, case)  # 이유에 맞는 PermissionDenied를 낸다
    return fresh


def lookup_uid_by_email(email: str) -> str:
    """Firebase Authentication에서 이메일로 uid를 찾는다.

    오류는 모두 화면에 보여 줄 수 있는 UserAdminError 계열로 바꾼다.
        계정 없음 → UserNotFoundError / 이메일 형식 오류 → UserAdminError / 연결 오류 등 → UserAdminError
    firebase_admin 앱이 초기화되어 있어야 한다(`get_repo()`를 먼저 부르면 초기화된다).
    """
    from firebase_admin import auth as fb_auth
    from firebase_admin import exceptions as fb_exceptions

    try:
        return fb_auth.get_user_by_email(email).uid
    except fb_auth.UserNotFoundError as exc:  # FirebaseError의 하위 클래스라 먼저 잡는다
        raise UserNotFoundError(
            f"{email} 계정이 없습니다. Firebase 콘솔의 Authentication에서 계정을 먼저 만들어 주세요."
        ) from exc
    except ValueError as exc:
        raise UserAdminError(f"이메일 형식이 올바르지 않습니다: {email}") from exc
    except fb_exceptions.FirebaseError as exc:
        raise UserAdminError("Firebase에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.") from exc


def change_role(
    repo: Repo,
    actor: Any,
    *,
    email: str,
    role: str,
    lookup_uid: Callable[[str], str] | None = None,
) -> UserRecord:
    """`email` 사용자의 역할을 `role`로 지정한다(처음 지정도 같은 함수). 관리자만 가능.

    `actor`는 지금 로그인한 사용자(uid, role)다. 권한은 세션의 role이 아니라 저장소에서 다시 읽은
    역할로 검사한다(`require_fresh`). `lookup_uid`는 테스트에서 가짜를 넣으려는 용도다.
    """
    fresh = require_fresh(repo, actor, USER_MANAGE)
    lookup_uid = lookup_uid or lookup_uid_by_email

    email = (email or "").strip()
    if not email:
        raise UserAdminError("이메일을 입력해 주세요.")
    if role not in ROLE_LABELS:
        raise UserAdminError(f"알 수 없는 역할입니다: {role!r}")

    uid = lookup_uid(email)
    current = repo.get_user(uid)
    if current is not None and current.role == ADMIN and role != ADMIN:
        ensure_not_last_admin(repo, uid)

    return repo.set_user_role(uid, email=email, role=role, actor_uid=fresh["uid"])


def ensure_not_last_admin(repo: Repo, uid: str) -> None:
    # 사용자 수가 적은 프로젝트라 목록 한 번(최대 100명)으로 센다.
    other_admins = [u for u in repo.list_users() if u.role == ADMIN and u.uid != uid]
    if not other_admins:
        raise LastAdminError("마지막 관리자의 역할은 바꿀 수 없습니다. 다른 사용자를 먼저 관리자로 지정해 주세요.")
