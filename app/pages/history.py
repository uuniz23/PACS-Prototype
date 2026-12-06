"""이력 화면 (뼈대). 상태 변경·처리 이력 조회는 이후 구현한다."""

from app.components.placeholder import render_placeholder


def render_history_page() -> None:
    render_placeholder("🕘 이력", "케이스의 상태 변경과 처리 기록을 시간순으로 봅니다.", "T13")
