"""케이스 등록 화면 (뼈대). 등록 폼과 영상 업로드는 T08·T09에서 구현한다."""

from app.components.placeholder import render_placeholder


def render_register_page() -> None:
    render_placeholder("➕ 케이스 등록", "모의 케이스를 등록합니다. (실제 환자 정보는 입력하지 않습니다)", "T08")
