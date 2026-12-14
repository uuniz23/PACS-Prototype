"""PACS Prototype - Streamlit 메인 진입점 (로그인, 사이드바 메뉴, 화면 연결)"""

import streamlit as st

from app.components.session import is_logged_in
from app.components.sidebar import render_sidebar
from app.components.theme import APP_CSS
from app.pages.case import render_case_page
from app.pages.history import render_history_page
from app.pages.login import render_login_page
from app.pages.register import render_register_page
from app.pages.review import render_review_page
from app.pages.user import render_user_page
from app.pages.viewer import render_viewer_page

# 사이드바 메뉴 이름 → 화면 함수. 메뉴를 추가·변경할 때는 여기만 고친다.
# 메뉴 아이콘은 이 순서대로 app/components/theme.py의 MENU_ICONS에서 붙는다(순서를 바꾸면 그쪽도 맞춘다).
ROUTES = {
    "케이스 목록": render_case_page,
    "케이스 등록": render_register_page,
    "상세·뷰어": render_viewer_page,
    "검토": render_review_page,
    "이력": render_history_page,
    "사용자": render_user_page,
}


def main():
    st.set_page_config(
        page_title="PACS Team",
        page_icon=":material/add_box:",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    # 로그인 전에는 로그인 화면만 보여 주고 여기서 멈춘다.
    if not is_logged_in():
        render_login_page()
        st.stop()

    st.html(APP_CSS)
    selected_page = render_sidebar(list(ROUTES))
    ROUTES[selected_page]()


if __name__ == "__main__":
    main()
