"""케이스 페이지: 검사 목록 검색, 상세 확인, 판독 상태 변경."""

import streamlit as st

from app.components.session import get_current_user
from app.services.history import add_event, make_event

STATUSES = ["대기", "판독중", "판독완료"]


def render_case_page():
    st.title("📁 케이스")
    st.caption("검사 케이스를 검색하고 판독 상태를 변경합니다.")

    df = st.session_state.data

    c1, c2, c3 = st.columns([2, 1, 1])
    keyword = c1.text_input("검색 (접수번호 / 환자 ID)", key="case_keyword").strip()
    statuses = c2.multiselect("판독 상태", STATUSES, default=STATUSES)
    urgencies = c3.multiselect("긴급도", ["보통", "긴급", "응급"], default=["보통", "긴급", "응급"])

    view = df[df["status"].isin(statuses) & df["urgency"].isin(urgencies)]
    if keyword:
        mask = view["accession_no"].str.contains(keyword, case=False, regex=False) | view[
            "patient_id"
        ].str.contains(keyword, case=False, regex=False)
        view = view[mask]

    st.write(f"총 **{len(view)}건**")
    st.dataframe(view, use_container_width=True, hide_index=True)

    st.subheader("판독 상태 변경")
    if view.empty:
        st.info("조건에 맞는 케이스가 없습니다.")
        return

    with st.form("status_form"):
        a, b = st.columns(2)
        accession_no = a.selectbox("케이스(접수번호)", view["accession_no"].tolist())
        new_status = b.selectbox("변경할 상태", STATUSES)
        if st.form_submit_button("상태 변경", use_container_width=True):
            idx = df.index[df["accession_no"] == accession_no][0]
            old_status = df.at[idx, "status"]
            if old_status == new_status:
                st.warning("현재 상태와 같습니다.")
            else:
                df.at[idx, "status"] = new_status
                st.session_state.data = df
                user = get_current_user()
                st.session_state.history = add_event(
                    st.session_state.get("history", []),
                    make_event(user.email if user else "-", "상태 변경", accession_no, f"{old_status} → {new_status}"),
                )
                st.success(f"{accession_no}: {old_status} → {new_status}")
                st.rerun()
