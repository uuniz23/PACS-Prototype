"""사이드바 네비게이션 컴포넌트"""

import streamlit as st

from app.components.session import get_current_role, get_current_user, get_role_error, is_fake_user, logout
from app.services.permissions import ROLE_LABELS


def render_sidebar(pages: list[str]) -> str:
    """사이드바를 렌더링하고 선택된 페이지 이름을 반환합니다."""
    with st.sidebar:
        st.markdown("## 🏥 **PACS**")
        user = get_current_user()
        if user is not None:
            st.markdown(f"👤 {user.email}")
            role = get_current_role()
            if role in ROLE_LABELS:
                st.caption(f"역할: {ROLE_LABELS[role]}")
            else:
                st.warning("역할이 지정되지 않았습니다. 관리자에게 역할 지정을 요청해 주세요.")
                if get_role_error():
                    st.caption(get_role_error())
            if is_fake_user(user):
                # TODO(T19): 가짜 로그인과 함께 제거
                st.warning("⚠️ 개발용 가짜 로그인 사용 중")
            if st.button("로그아웃", use_container_width=True):
                logout()
                st.rerun()

        st.divider()

        return st.radio(
            "메뉴 바로가기",
            options=pages,
            key="current_page",
            label_visibility="collapsed",
        )
