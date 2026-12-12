"""사이드바 네비게이션 컴포넌트

위에서부터 로고 → 메뉴 → (맨 아래) 계정 정보·로그아웃 순서다. 모양은 app/components/theme.py에 있다.
"""

import html

import streamlit as st

from app.components.session import get_current_role, get_current_user, get_role_error, logout
from app.components.theme import SIDEBAR_LOGO_HTML
from app.services.permissions import ROLE_LABELS


def render_sidebar(pages: list[str]) -> str:
    """사이드바를 렌더링하고 선택된 페이지 이름을 반환합니다."""
    with st.sidebar:
        st.html(SIDEBAR_LOGO_HTML)
        selected = st.radio(
            "메뉴 바로가기",
            options=pages,
            key="current_page",
            label_visibility="collapsed",
        )

        user = get_current_user()
        if user is not None:
            email = html.escape(user.email or "")
            initial = html.escape((user.email or "?")[:1].upper())
            role = get_current_role()
            # 역할은 이메일 옆 배지로 보인다. 역할이 없으면 배지 없이 아래 안내가 나온다.
            badge = (
                f'<span class="pacs-role-badge" title="역할: {ROLE_LABELS[role]}">{ROLE_LABELS[role]}</span>'
                if role in ROLE_LABELS
                else ""
            )
            st.markdown(
                f'<div class="pacs-side-user"><div class="pacs-side-avatar">{initial}</div>'
                f'<div class="pacs-side-who"><span class="pacs-side-email">{email}</span>{badge}</div></div>',
                unsafe_allow_html=True,
            )
            if role not in ROLE_LABELS:
                st.warning("역할이 지정되지 않았습니다. 관리자에게 역할 지정을 요청해 주세요.")
                if get_role_error():
                    st.caption(get_role_error())
            if st.button("로그아웃", use_container_width=True):
                logout()
                st.rerun()
        return selected
