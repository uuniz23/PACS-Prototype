"""앱 뼈대 테스트 (Streamlit AppTest).

로그인 후 사이드바의 모든 메뉴가 오류 없이 화면(제목)을 그리는지,
개발용 가짜 로그인이 기본으로 꺼져 있고 설정했을 때만 동작하는지 확인한다.
Firebase는 호출하지 않고 requests.post를 가짜로 바꾼다.
"""

import pytest
from streamlit.testing.v1 import AppTest

from app.services import auth

SUCCESS = {
    "localId": "uid-1",
    "email": "reviewer@example.com",
    "idToken": "id-token",
    "refreshToken": "refresh-token",
    "expiresIn": "3600",
}


class FakeResponse:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data


@pytest.fixture(autouse=True)
def firebase(monkeypatch):
    def fake_post(url, *, params, json, timeout):
        return FakeResponse(200, SUCCESS)

    monkeypatch.setattr(auth.requests, "post", fake_post)


def new_app(dev_secret=None):
    at = AppTest.from_file("../streamlit_app.py", default_timeout=30)
    at.secrets["firebase"] = {"api_key": "test-api-key"}
    if dev_secret is not None:
        at.secrets["dev"] = dev_secret
    return at.run()


def fake_buttons(at):
    return [b for b in at.button if "개발용" in b.label]


def is_login_page(at):
    return any("로그인" in t.value for t in at.title)


# ---------------------------------------------------------------- 메뉴 뼈대


def test_every_menu_page_renders_a_title():
    at = new_app()
    at.text_input[0].input("reviewer@example.com")
    at.text_input[1].input("pw")
    at.button[0].click().run()
    assert not is_login_page(at)

    options = list(at.sidebar.radio[0].options)
    assert len(options) >= 5
    for option in options:
        at.sidebar.radio[0].set_value(option).run()
        assert not at.exception, option
        assert len(at.title) == 1, f"{option}: 화면이 라우팅되지 않았거나 제목이 없음"


# ---------------------------------------------------------------- 개발용 가짜 로그인


def test_fake_login_is_off_by_default():
    at = new_app()
    assert is_login_page(at)
    assert fake_buttons(at) == []


@pytest.mark.parametrize("value", [False, "true", 1])
def test_fake_login_stays_off_unless_exactly_true(value):
    at = new_app({"fake_login": value})
    assert fake_buttons(at) == []


def test_fake_login_works_when_enabled_and_shows_warning():
    at = new_app({"fake_login": True})
    assert any("가짜 로그인" in w.value for w in at.warning)

    fake_buttons(at)[0].click().run()
    assert not at.exception
    assert not is_login_page(at)
    assert any("가짜 로그인" in w.value for w in at.sidebar.warning)
