"""검토·이력 화면이 같이 쓰는 "어느 케이스를 볼지" 입력칸.

케이스 목록에서 행을 고르면 `selected_case_id`에 ID가 들어 있으므로 그 값을 먼저 채워 보여 준다.
직접 ID를 입력해 바꿀 수도 있고, 바꾼 값은 다시 `selected_case_id`에 저장해 다른 화면에서도 이어진다.
"""

from __future__ import annotations

import streamlit as st

SELECTED_CASE_KEY = "selected_case_id"  # 케이스 목록(app/pages/case.py)에서 고른 케이스


def pick_case_id(key: str) -> str:
    """입력된(또는 목록에서 고른) 케이스 ID. 비어 있으면 빈 문자열."""
    value = st.text_input(
        "케이스 ID",
        value=st.session_state.get(SELECTED_CASE_KEY, ""),
        key=key,
        placeholder="케이스 목록에서 행을 고르거나 ID를 입력하세요",
    ).strip()
    if value:
        st.session_state[SELECTED_CASE_KEY] = value
    return value
