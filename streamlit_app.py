"""PACS Team - Streamlit 메인 진입점"""

import streamlit as st
from app.components.session import is_logged_in
from app.utils.helpers import init_session_state
from app.components.sidebar import render_sidebar
from app.pages.case import render_case_page
from app.pages.register import render_register_page
from app.pages.history import render_history_page
from app.pages.user import render_user_page
from app.pages.login import render_login_page


def main():
    st.set_page_config(
        page_title="PACS Team - 의료영상 모니터링",
        page_icon="🏥",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    # 0. 로그인 전에는 로그인 화면만 보여 주고 여기서 멈춘다.
    if not is_logged_in():
        render_login_page()
        st.stop()

    # 1. 세션 상태 초기화
    init_session_state()

    # 2. 사이드바 네비게이션 렌더링
    selected_page = render_sidebar()

    # 3. 페이지 라우팅
    if selected_page == "케이스":
        render_case_page()
    elif selected_page == "등록":
        render_register_page()
    elif selected_page == "이력":
        render_history_page()
    elif selected_page == "사용자":
        render_user_page()


if __name__ == "__main__":
    main()
