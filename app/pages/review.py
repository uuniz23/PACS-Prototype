"""검토 화면 (뼈대). 상태 변경은 T13, 메모·리포트는 T14에서 구현한다."""

from app.components.placeholder import render_placeholder


def render_review_page() -> None:
    render_placeholder("✅ 검토", "검토 상태를 바꾸고 메모·리포트를 남깁니다.", "T13·T14")
