"""케이스 상세·뷰어 화면 (뼈대). 뷰어는 T10, 박스 편집·ROI는 T11, 처리 실행은 T12에서 구현한다."""

from app.components.placeholder import render_placeholder


def render_viewer_page() -> None:
    render_placeholder("🖼️ 상세·뷰어", "영상을 보고 처리 결과를 비교합니다.", "T10~T12")
