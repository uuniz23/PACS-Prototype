"""이력 페이지: 등록·상태 변경 기록 조회."""

import pandas as pd
import streamlit as st

from app.services.history import HISTORY_COLUMNS


def render_history_page():
    st.title("🕘 이력")
    st.caption("이 세션에서 수행한 등록·상태 변경 기록입니다. (새로고침하면 초기화됩니다)")

    history = st.session_state.get("history", [])
    if not history:
        st.info("아직 기록된 이력이 없습니다.")
        return

    df = pd.DataFrame(history, columns=HISTORY_COLUMNS)
    actions = sorted(df["action"].unique())
    selected = st.multiselect("작업 유형", actions, default=actions)
    df = df[df["action"].isin(selected)]

    st.dataframe(
        df.rename(columns={"timestamp": "일시", "user": "사용자", "action": "작업", "accession_no": "접수번호", "detail": "내용"}),
        use_container_width=True,
        hide_index=True,
    )
    st.download_button("📥 이력 CSV 다운로드", df.to_csv(index=False).encode("utf-8-sig"), "pacs_history.csv", "text/csv")
