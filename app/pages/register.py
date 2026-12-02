"""등록 페이지: 신규 영상검사 등록."""

from datetime import datetime

import pandas as pd
import streamlit as st

from app.components.session import get_current_user
from app.services.history import add_event, make_event


def render_register_page():
    st.title("➕ 등록")
    st.caption("신규 영상검사를 등록합니다. 등록된 건은 '대기' 상태로 시작합니다.")

    with st.form("new_study_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            patient_id = st.text_input("환자 ID")
            modality = st.selectbox("모달리티", ["CT", "MRI", "X-Ray", "Ultrasound", "Mammography"])
        with c2:
            body_part = st.selectbox("부위", ["Chest", "Brain", "Abdomen", "Spine", "Extremity"])
            department = st.selectbox("진료과", ["영상의학과", "신경과", "정형외과", "내과", "응급의학과"])
        with c3:
            urgency = st.selectbox("긴급도", ["보통", "긴급", "응급"])
            image_count = st.number_input("이미지 수(장)", min_value=1, max_value=2000, value=120)

        if st.form_submit_button("검사 등록", use_container_width=True):
            if not patient_id.strip():
                st.error("환자 ID를 입력해 주세요.")
                return
            now = datetime.now()
            new_row = {
                "accession_no": f"ACC{int(now.timestamp()) % 100000000}",
                "patient_id": patient_id.strip(),
                "timestamp": now,
                "modality": modality,
                "body_part": body_part,
                "department": department,
                "status": "대기",
                "image_count": int(image_count),
                "urgency": urgency,
            }
            st.session_state.data = pd.concat([pd.DataFrame([new_row]), st.session_state.data], ignore_index=True)
            user = get_current_user()
            st.session_state.history = add_event(
                st.session_state.get("history", []),
                make_event(user.email if user else "-", "등록", new_row["accession_no"], f"{modality} / {body_part} / {urgency}"),
            )
            st.success(f"신규 검사(접수번호: {new_row['accession_no']})가 등록되었습니다.")
