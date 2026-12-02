"""사이드바 네비게이션 및 전역 설정 컴포넌트"""

import streamlit as st

from app.components.session import get_current_user, logout

PAGES = ["케이스", "등록", "이력", "사용자"]
PAGE_LABELS = {"케이스": "📁 케이스", "등록": "➕ 등록", "이력": "🕘 이력", "사용자": "👤 사용자"}


def render_sidebar() -> str:
    """사이드바를 렌더링하고 선택된 페이지 이름을 반환합니다."""
    with st.sidebar:
        st.markdown("## 🏥 **PACS Dashboard**")
        st.caption("의료영상 저장전송시스템 모니터링")
        user = get_current_user()
        if user is not None:
            st.markdown(f"👤 {user.email}")
            if st.button("로그아웃", use_container_width=True):
                logout()
                st.rerun()

        st.divider()

        # 네비게이션
        selected_page = st.radio(
            "메뉴 바로가기",
            options=PAGES,
            format_func=lambda name: PAGE_LABELS[name],
            key="current_page",
            label_visibility="collapsed",
        )

        st.divider()

        # 앱 정보 / 상태
        st.markdown("### ⚙️ 시스템 상태")
        st.success("🟢 PACS 서버: 정상 가동 중")
        st.info("📦 스토리지 사용량: 68% (3.4TB / 5TB)")

        st.divider()
        st.caption("PACS Team v1.0.0")

    return selected_page
