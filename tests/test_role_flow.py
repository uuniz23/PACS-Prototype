"""로그인 후 역할 적용 테스트 (Streamlit AppTest).

로그인할 때 users 문서의 역할을 읽어 세션에 두고, 사이드바와 사용자 화면이 역할에 맞게 보이는지 확인한다.
Firebase는 호출하지 않는다: requests.post(로그인)와 get_repo(저장소)를 가짜로 바꾼다.
"""

import pytest
from streamlit.testing.v1 import AppTest

from app.services import auth, firebase_client
from tests.fakes.memory_repo import InMemoryRepo

UID = "uid-1"
EMAIL = "someone@example.com"


class FakeResponse:
    status_code = 200

    def json(self):
        return {"localId": UID, "email": EMAIL, "idToken": "t", "refreshToken": "r", "expiresIn": "3600"}


@pytest.fixture(autouse=True)
def fake_login(monkeypatch):
    monkeypatch.setattr(auth.requests, "post", lambda *a, **kw: FakeResponse())


@pytest.fixture
def repo(monkeypatch):
    r = InMemoryRepo()
    monkeypatch.setattr(firebase_client, "get_repo", lambda secrets=None: r)
    return r


def login():
    at = AppTest.from_file("../streamlit_app.py", default_timeout=30)
    at.secrets["firebase"] = {"api_key": "test-api-key"}
    at.run()
    at.text_input[0].input(EMAIL)
    at.text_input[1].input("pw")
    at.button[0].click()
    return at.run()


def open_user_page(at):
    at.sidebar.radio[0].set_value("사용자").run()
    assert not at.exception
    return at


def test_로그인하면_역할을_읽어_세션과_사이드바에_보인다(repo):
    repo.put_user(UID, EMAIL, "reviewer")
    at = login()
    assert not at.exception
    assert at.session_state["auth_role"] == "reviewer"
    assert any("pacs-role-badge" in m.value and "검토자" in m.value for m in at.sidebar.markdown)  # 이메일 옆 배지
    assert not any("역할이 지정되지" in w.value for w in at.sidebar.warning)


def test_역할_문서가_없으면_역할_없음으로_안내한다(repo):
    at = login()
    assert not at.exception
    assert at.session_state["auth_role"] is None
    assert any("역할이 지정되지" in w.value for w in at.sidebar.warning)


def test_저장소를_못_쓰면_로그인은_되고_역할은_없다(monkeypatch):
    def broken(secrets=None):
        raise firebase_client.RepoConfigError("Firebase 키가 설정되지 않았습니다.")

    monkeypatch.setattr(firebase_client, "get_repo", broken)
    at = login()
    assert not at.exception
    assert at.session_state["auth_role"] is None
    assert any("Firebase 키" in c.value for c in at.sidebar.caption)


def test_관리자는_사용자_화면에서_역할_관리를_본다(repo):
    repo.put_user(UID, EMAIL, "admin")
    at = open_user_page(login())
    headings = [m.value for m in at.markdown]
    assert any("역할 관리" in h for h in headings)
    assert any(f.label == "역할" for f in at.selectbox)


@pytest.mark.parametrize("role", ["reviewer", "uploader"])
def test_관리자가_아니면_역할_관리가_보이지_않는다(repo, role):
    repo.put_user(UID, EMAIL, role)
    at = open_user_page(login())
    assert not any("역할 관리" in m.value for m in at.markdown)
    assert len(at.selectbox) == 0


def test_관리자가_바꾼_역할은_다음_로그인부터_반영된다(repo):
    repo.put_user(UID, EMAIL, "uploader")
    at = login()
    assert at.session_state["auth_role"] == "uploader"

    repo.set_user_role(UID, email=EMAIL, role="reviewer", actor_uid="u-admin")
    at.run()
    assert at.session_state["auth_role"] == "uploader"  # 지금 세션은 그대로

    at.sidebar.button[0].click().run()  # 로그아웃
    at.text_input[0].input(EMAIL)
    at.text_input[1].input("pw")
    at.button[0].click().run()
    assert at.session_state["auth_role"] == "reviewer"


def test_로그인_중에_강등된_관리자는_역할_관리에서_막히고_세션이_고쳐진다(repo, monkeypatch):
    from app.services import user_admin

    repo.put_user(UID, EMAIL, "admin")
    repo.put_user("uid-2", "other@example.com", "admin")
    monkeypatch.setattr(user_admin, "lookup_uid_by_email", lambda email: {"other@example.com": "uid-2"}[email])
    at = open_user_page(login())

    repo.set_user_role(UID, email=EMAIL, role="reviewer", actor_uid="uid-2")  # 다른 관리자가 나를 강등

    at.text_input[0].input("other@example.com")
    at.selectbox[0].set_value("uploader")
    next(b for b in at.button if b.label == "역할 지정").click().run()

    assert not at.exception
    assert any("역할이 바뀌었습니다" in w.value for w in at.warning)
    assert at.session_state["auth_role"] == "reviewer"
    assert repo.get_user("uid-2").role == "admin"  # 바뀌지 않았다
