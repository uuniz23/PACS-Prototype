"""사용자 화면 (뼈대). 역할 표시와 역할 관리는 Task08에서 구현한다."""

import streamlit as st

from app.components.session import get_current_user


def render_user_page() -> None:
    st.title("👤 사용자")

    user = get_current_user()
    if user is None:
        st.warning("로그인 정보가 없습니다.")
        return

    with st.container(border=True):
        st.markdown("### 계정 정보")
        st.write(f"**이메일**: {user.email}")
    st.info("준비 중입니다. 역할 표시와 역할 관리는 Task08에서 구현")
