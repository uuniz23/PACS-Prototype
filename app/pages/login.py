"""로그인 화면. 로그인 전에는 이 화면만 보인다.

왼쪽은 프로젝트 소개(HTML), 오른쪽은 Streamlit 로그인 폼이다. 모양은 app/components/login_theme.py에 있다.
화면이 좁으면 소개 영역은 숨기고 폼만 보인다.
"""

import streamlit as st

from app.components.login_theme import BRAND_PANEL_HTML, LOGIN_CSS, LOGIN_NOTE_HTML
from app.components.session import set_current_user
from app.services import firebase_client
from app.services.auth import AuthError, sign_in
from app.services.user_admin import fetch_role


def _load_role(uid: str) -> tuple[str | None, str | None]:
    """users 문서에서 역할을 읽는다. (역할, 안내문). 읽지 못해도 로그인은 되고 역할은 없음(None)이 된다."""
    try:
        return fetch_role(firebase_client.get_repo(), uid), None
    except firebase_client.RepoConfigError as exc:
        return None, exc.message
    except Exception:  # 네트워크 오류 등: 로그인 자체는 막지 않는다
        return None, "역할 정보를 불러오지 못했습니다. 잠시 후 다시 로그인해 주세요."


def render_login_page() -> None:
    st.html(LOGIN_CSS)
    brand, form_col = st.columns([1.1, 1], gap="large", vertical_alignment="center")
    with brand:
        st.html(BRAND_PANEL_HTML)
    with form_col:
        _render_login_form()


def _render_login_form() -> None:
    with st.container(key="login-form"):  # 너비·가운데 맞춤은 login_theme.py의 .st-key-login-form
        st.title("로그인", anchor=False)
        st.caption("발급받은 계정의 이메일과 비밀번호를 입력하세요.")

        # key를 주지 않아 비밀번호가 session_state에 남지 않게 한다.
        with st.form("login_form"):
            email = st.text_input("이메일", placeholder="name@example.com")
            password = st.text_input("비밀번호", type="password")
            submitted = st.form_submit_button("로그인", type="primary", use_container_width=True)
        feedback = st.container()  # 오류는 로그인 버튼 바로 아래, 안내 상자보다 위에 보인다
        st.html(LOGIN_NOTE_HTML)

        if not submitted:
            return

        try:
            with feedback, st.spinner("로그인 중..."):
                user = sign_in(email, password)
        except AuthError as err:
            feedback.error(err.message)
            return

        role, role_error = _load_role(user.uid)
        set_current_user(user, role=role, role_error=role_error)
        st.rerun()
