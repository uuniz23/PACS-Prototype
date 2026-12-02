"""사용자 페이지: 로그인 계정 정보와 내 작업 요약."""

import streamlit as st

from app.components.session import get_current_user, logout


def render_user_page():
    st.title("👤 사용자")

    user = get_current_user()
    if user is None:
        st.warning("로그인 정보가 없습니다.")
        return

    with st.container(border=True):
        st.markdown("### 계정 정보")
        st.write(f"**이메일**: {user.email}")
        st.write(f"**UID**: `{user.uid}`")

    history = st.session_state.get("history", [])
    mine = [h for h in history if h["user"] == user.email]
    c1, c2 = st.columns(2)
    c1.metric("내 작업 수(이 세션)", f"{len(mine)}건")
    c2.metric("등록한 검사", f"{sum(h['action'] == '등록' for h in mine)}건")

    if st.button("로그아웃"):
        logout()
        st.rerun()
