"""케이스 목록 화면 (뼈대). 검색·필터·목록은 T08에서 구현한다."""

from app.components.placeholder import render_placeholder


def render_case_page() -> None:
    render_placeholder("📁 케이스 목록", "케이스를 검색하고 상태별로 확인합니다.", "T08")
