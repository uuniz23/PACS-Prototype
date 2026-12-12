"""앱 뼈대 테스트 (Streamlit AppTest).

로그인 후 사이드바의 모든 메뉴가 오류 없이 화면(제목)을 그리는지,
개발용 가짜 로그인(제출 전에 제거함)이 설정을 켜도 다시 나타나지 않는지 확인한다.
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


# ---------------------------------------------------------------- 개발용 가짜 로그인 (제거됨)


@pytest.mark.parametrize("dev_secret", [None, {"fake_login": True}])
def test_개발용_로그인_버튼이_없고_예전_설정을_켜도_나타나지_않는다(dev_secret):
    at = new_app(dev_secret)
    assert is_login_page(at)
    assert fake_buttons(at) == []
    assert not any("가짜 로그인" in w.value for w in at.warning)


# ---------------------------------------------------------------- 화면 모양 (메뉴 이름·아이콘)


def test_메뉴_이름에_이모지가_없고_아이콘_수가_메뉴_수와_같다():
    import streamlit_app
    from app.components.theme import MENU_ICONS

    assert all(name.replace("·", "").replace(" ", "").isalnum() for name in streamlit_app.ROUTES)
    assert len(MENU_ICONS) == len(streamlit_app.ROUTES)  # CSS가 n번째 메뉴에 n번째 아이콘을 붙인다


def test_로그인_후_공통_스타일이_들어가고_로고가_보인다():
    at = new_app()
    at.text_input[0].input("reviewer@example.com")
    at.text_input[1].input("pw")
    at.button[0].click().run()
    bodies = [h.proto.body for h in at.get("html")]
    assert any("stAppDeployButton" in b for b in bodies)  # 공통 CSS (Deploy·메뉴 숨김)
    assert any("pacs-side-logo" in b for b in bodies)  # 사이드바 로고
    assert not any("pacs-brand" in b for b in bodies)  # 로그인 화면 CSS·소개 영역은 남지 않는다
