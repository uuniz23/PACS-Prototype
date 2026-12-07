"""역할 읽기와 역할 관리 테스트. Firebase 없이 InMemoryRepo와 가짜 이메일 조회를 쓴다."""

import sys
import types

import pytest

from app.services.permissions import USER_MANAGE, PermissionDenied
from app.services.user_admin import (
    LastAdminError,
    RoleChangedError,
    UserAdminError,
    UserNotFoundError,
    change_role,
    fetch_role,
    lookup_uid_by_email,
    refresh_actor,
    require_fresh,
)
from tests.fakes.memory_repo import InMemoryRepo

UIDS = {"admin@x.com": "u-admin", "admin2@x.com": "u-admin2", "rev@x.com": "u-rev", "new@x.com": "u-new"}


def lookup(email):
    try:
        return UIDS[email]
    except KeyError:
        raise UserNotFoundError(f"{email} 계정이 없습니다.") from None


@pytest.fixture
def repo():
    r = InMemoryRepo()
    r.put_user("u-admin", "admin@x.com", "admin")
    r.put_user("u-rev", "rev@x.com", "reviewer")
    return r


ADMIN = {"uid": "u-admin", "email": "admin@x.com", "role": "admin"}
REVIEWER = {"uid": "u-rev", "email": "rev@x.com", "role": "reviewer"}


# ---------------------------------------------------------------- fetch_role


def test_fetch_role(repo):
    assert fetch_role(repo, "u-admin") == "admin"
    assert fetch_role(repo, "u-rev") == "reviewer"


def test_역할_문서가_없으면_None(repo):
    assert fetch_role(repo, "u-nobody") is None


# ---------------------------------------------------------------- change_role


def test_관리자는_새_사용자에게_역할을_지정한다(repo):
    saved = change_role(repo, ADMIN, email="new@x.com", role="uploader", lookup_uid=lookup)
    assert (saved.uid, saved.role) == ("u-new", "uploader")
    assert fetch_role(repo, "u-new") == "uploader"

    [log] = repo.list_role_history()
    assert (log.uid, log.from_role, log.to_role, log.actor_uid) == ("u-new", None, "uploader", "u-admin")


def test_역할_변경도_기록된다(repo):
    change_role(repo, ADMIN, email="rev@x.com", role="uploader", lookup_uid=lookup)
    [log] = repo.list_role_history()
    assert (log.from_role, log.to_role) == ("reviewer", "uploader")


def test_이메일_앞뒤_공백은_무시한다(repo):
    saved = change_role(repo, ADMIN, email="  new@x.com ", role="reviewer", lookup_uid=lookup)
    assert saved.email == "new@x.com"


@pytest.mark.parametrize("actor", [REVIEWER, {"uid": "u-up", "role": "uploader"}, {"uid": "u-x", "role": None}])
def test_관리자가_아니면_거부하고_바꾸지_않는다(repo, actor):
    with pytest.raises(PermissionDenied):
        change_role(repo, actor, email="rev@x.com", role="admin", lookup_uid=lookup)
    assert fetch_role(repo, "u-rev") == "reviewer"
    assert repo.list_role_history() == []


def test_마지막_관리자는_스스로_관리자를_내려놓을_수_없다(repo):
    with pytest.raises(LastAdminError):
        change_role(repo, ADMIN, email="admin@x.com", role="reviewer", lookup_uid=lookup)
    assert fetch_role(repo, "u-admin") == "admin"
    assert repo.list_role_history() == []


def test_다른_관리자가_있으면_관리자를_내릴_수_있다(repo):
    change_role(repo, ADMIN, email="admin2@x.com", role="admin", lookup_uid=lookup)
    change_role(repo, ADMIN, email="admin@x.com", role="reviewer", lookup_uid=lookup)
    assert fetch_role(repo, "u-admin") == "reviewer"
    assert fetch_role(repo, "u-admin2") == "admin"


def test_관리자를_관리자로_다시_지정하는_것은_막지_않는다(repo):
    change_role(repo, ADMIN, email="admin@x.com", role="admin", lookup_uid=lookup)
    assert repo.list_role_history() == []  # 바뀐 것이 없으므로 기록도 없다


@pytest.mark.parametrize("email", ["", "   ", None])
def test_빈_이메일은_거부(repo, email):
    with pytest.raises(UserAdminError):
        change_role(repo, ADMIN, email=email, role="reviewer", lookup_uid=lookup)


def test_모르는_역할은_거부(repo):
    with pytest.raises(UserAdminError):
        change_role(repo, ADMIN, email="rev@x.com", role="superuser", lookup_uid=lookup)


def test_없는_계정이면_UserNotFoundError(repo):
    with pytest.raises(UserNotFoundError):
        change_role(repo, ADMIN, email="ghost@x.com", role="reviewer", lookup_uid=lookup)


# ---------------------------------------------------------------- 로그인 중에 역할이 바뀐 경우 (PR #26 리뷰)


ADMIN2 = {"uid": "u-admin2", "email": "admin2@x.com", "role": "admin"}


def test_강등된_관리자는_세션에_admin이_남아_있어도_권한을_되찾을_수_없다(repo):
    # 관리자 A(u-admin)와 B(u-admin2)가 있다. A는 로그인해 있고 세션 역할은 admin이다.
    repo.put_user("u-admin2", "admin2@x.com", "admin")
    # B가 A를 검토자로 바꾼다.
    change_role(repo, ADMIN2, email="admin@x.com", role="reviewer", lookup_uid=lookup)
    history_before = repo.list_role_history()

    # A가 세션에 남은 admin으로 자기를 되돌리거나 B를 바꾸려 하면 거부된다.
    for email, role in (("admin@x.com", "admin"), ("admin2@x.com", "uploader")):
        with pytest.raises(RoleChangedError) as info:
            change_role(repo, ADMIN, email=email, role=role, lookup_uid=lookup)
        assert info.value.current_role == "reviewer"
        assert "다시 로그인" in info.value.message

    assert fetch_role(repo, "u-admin") == "reviewer"
    assert fetch_role(repo, "u-admin2") == "admin"
    assert repo.list_role_history() == history_before


def test_역할_문서가_없어진_사용자는_세션이_admin이어도_거부(repo):
    ghost = {"uid": "u-ghost", "email": "ghost@x.com", "role": "admin"}
    with pytest.raises(RoleChangedError) as info:
        change_role(repo, ghost, email="rev@x.com", role="admin", lookup_uid=lookup)
    assert info.value.current_role is None
    assert fetch_role(repo, "u-rev") == "reviewer"


def test_RoleChangedError는_PermissionDenied로도_잡힌다(repo):
    with pytest.raises(PermissionDenied):
        change_role(repo, {"uid": "u-ghost", "role": "admin"}, email="rev@x.com", role="admin", lookup_uid=lookup)


def test_역할이_그대로인_비관리자는_보통의_PermissionDenied(repo):
    with pytest.raises(PermissionDenied) as info:
        require_fresh(repo, REVIEWER, USER_MANAGE)
    assert not isinstance(info.value, RoleChangedError)


def test_refresh_actor와_require_fresh는_저장소의_역할을_돌려준다(repo):
    assert refresh_actor(repo, ADMIN) == {"uid": "u-admin", "email": "admin@x.com", "role": "admin"}
    assert refresh_actor(repo, {"uid": "u-rev", "role": "admin"})["role"] == "reviewer"
    assert require_fresh(repo, ADMIN, USER_MANAGE)["role"] == "admin"


def test_변경_기록의_실행자는_저장소에서_확인한_사용자다(repo):
    change_role(repo, ADMIN, email="new@x.com", role="uploader", lookup_uid=lookup)
    assert repo.list_role_history()[0].actor_uid == "u-admin"


# ---------------------------------------------------------------- 이메일 조회 오류 (PR #26 리뷰)


class _FakeFirebaseError(Exception):
    pass


class _FakeUserNotFound(_FakeFirebaseError):
    pass


def _install_fake_firebase(monkeypatch, behavior):
    """firebase_admin.auth.get_user_by_email을 가짜로 바꾼다(실제 패키지가 없어도 동작)."""
    auth = types.SimpleNamespace(get_user_by_email=behavior, UserNotFoundError=_FakeUserNotFound)
    exceptions = types.SimpleNamespace(FirebaseError=_FakeFirebaseError)
    pkg = types.ModuleType("firebase_admin")
    pkg.auth = auth
    pkg.exceptions = exceptions
    monkeypatch.setitem(sys.modules, "firebase_admin", pkg)
    monkeypatch.setitem(sys.modules, "firebase_admin.auth", auth)
    monkeypatch.setitem(sys.modules, "firebase_admin.exceptions", exceptions)


def _raise(exc):
    def behavior(email):
        raise exc

    return behavior


def test_이메일로_uid를_찾는다(monkeypatch):
    _install_fake_firebase(monkeypatch, lambda email: types.SimpleNamespace(uid="u-found"))
    assert lookup_uid_by_email("a@x.com") == "u-found"


def test_계정이_없으면_UserNotFoundError(monkeypatch):
    _install_fake_firebase(monkeypatch, _raise(_FakeUserNotFound("no user")))
    with pytest.raises(UserNotFoundError):
        lookup_uid_by_email("a@x.com")


def test_이메일_형식이_틀리면_UserAdminError(monkeypatch):
    _install_fake_firebase(monkeypatch, _raise(ValueError("Malformed email address")))
    with pytest.raises(UserAdminError) as info:
        lookup_uid_by_email("abc")
    assert not isinstance(info.value, UserNotFoundError)
    assert "형식" in info.value.message


def test_Firebase_연결_오류는_UserAdminError(monkeypatch):
    _install_fake_firebase(monkeypatch, _raise(_FakeFirebaseError("unavailable")))
    with pytest.raises(UserAdminError) as info:
        lookup_uid_by_email("a@x.com")
    assert "연결" in info.value.message


def test_change_role은_기본으로_lookup_uid_by_email을_쓴다(monkeypatch, repo):
    _install_fake_firebase(monkeypatch, _raise(ValueError("Malformed email address")))
    with pytest.raises(UserAdminError):
        change_role(repo, ADMIN, email="abc", role="reviewer")
