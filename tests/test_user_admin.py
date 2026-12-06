"""역할 읽기와 역할 관리 테스트. Firebase 없이 InMemoryRepo와 가짜 이메일 조회를 쓴다."""

import pytest

from app.services.permissions import PermissionDenied
from app.services.user_admin import (
    LastAdminError,
    UserAdminError,
    UserNotFoundError,
    change_role,
    fetch_role,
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
