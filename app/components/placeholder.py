"""아직 구현하지 않은 화면에 쓰는 '준비 중' 표시. 각 화면은 구현되는 작업(T##)에서 이 호출을 실제 화면으로 바꾼다."""

import streamlit as st


def render_placeholder(title: str, caption: str, task: str) -> None:
    st.title(title, anchor=False)
    st.caption(caption)
    st.info(f"준비 중입니다. ({task}에서 구현)")
