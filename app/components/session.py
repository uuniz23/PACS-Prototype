"""로그인 상태(세션) 관리.

로그인한 사용자는 st.session_state에 AuthUser로 저장한다. 비밀번호는 저장하지 않는다.
역할(role)은 로그인할 때 users 문서에서 한 번 읽어 함께 저장한다. 관리자가 역할을 바꾸면
그 사용자의 다음 로그인부터 반영된다. 역할 문서가 없으면 None(= 아무 권한 없음)이다.
세션은 브라우저 탭 단위이므로 새로고침하면 다시 로그인해야 한다.
"""

from __future__ import annotations

import streamlit as st

from app.services.auth import AuthUser

_USER_KEY = "auth_user"
_ROLE_KEY = "auth_role"
_ROLE_ERROR_KEY = "auth_role_error"

# ---- 개발용 가짜 로그인 ------------------------------------------------
# TODO(T19): 이 구역 전체(상수·함수 3개)와 로그인 화면·사이드바의 관련 코드를 삭제한다.
# secrets.toml의 [dev] fake_login = true 일 때만 켜진다. 기본은 꺼짐이며,
# 설정을 읽다가 오류가 나도 꺼진 것으로 본다.
_FAKE_UID = "dev-fake-user"


def fake_login_enabled() -> bool:
    try:
        return st.secrets["dev"]["fake_login"] is True
    except Exception:
        return False


def make_fake_user() -> AuthUser:
    return AuthUser(uid=_FAKE_UID, email="dev-user@example.invalid", id_token="", refresh_token="", expires_in=0)


def is_fake_user(user: AuthUser) -> bool:
    return user.uid == _FAKE_UID


# ------------------------------------------------------------------------


def get_current_user() -> AuthUser | None:
    """로그인한 사용자를 돌려준다. 로그인 전이면 None."""
    return st.session_state.get(_USER_KEY)


def is_logged_in() -> bool:
    return get_current_user() is not None


def set_current_user(user: AuthUser, role: str | None = None, role_error: str | None = None) -> None:
    """로그인 처리. `role_error`는 역할을 읽지 못했을 때 사이드바에 보여 줄 안내문이다."""
    st.session_state[_USER_KEY] = user
    st.session_state[_ROLE_KEY] = role
    st.session_state[_ROLE_ERROR_KEY] = role_error


def get_current_role() -> str | None:
    """로그인할 때 읽은 역할. 역할이 없거나 로그인 전이면 None."""
    return st.session_state.get(_ROLE_KEY)


def set_current_role(role: str | None) -> None:
    """세션의 역할만 고친다. 로그인 중에 역할이 바뀐 것을 알게 되었을 때 쓴다."""
    st.session_state[_ROLE_KEY] = role


def get_role_error() -> str | None:
    return st.session_state.get(_ROLE_ERROR_KEY)


def get_actor() -> dict | None:
    """권한 검사(can/require)에 넘길 현재 사용자 {"uid", "email", "role"}. 로그인 전이면 None."""
    user = get_current_user()
    if user is None:
        return None
    return {"uid": user.uid, "email": user.email, "role": get_current_role()}


def logout() -> None:
    """로그아웃. 이전 사용자의 화면 상태가 남지 않도록 세션 전체를 지운다."""
    st.session_state.clear()
