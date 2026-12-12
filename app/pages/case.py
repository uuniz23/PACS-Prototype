"""케이스 목록 화면: 역할별 범위의 케이스를 검색·필터하고, 행을 고르면 상세·뷰어로 이동한다.

- 범위: 관리자 전체 / 검토자 내 담당 / 등록자 내가 등록한 것 (`cases.list_visible_cases`)
- 상태 필터는 Repo 질의로, 검사 구분·담당자·등록일은 받아온 목록을 `core.case_filter`로 거른다.
- 케이스 ID를 입력하면 그 한 건만 읽는다(`cases.find_case`, 볼 권한도 확인).
- 사용자 정보는 서비스로만 읽는다: 이메일은 보이는 케이스의 사람만(`people_emails`),
  담당자 필터의 전체 검토자 후보는 관리자만(`assignee_candidates`). 나머지 역할은 보이는 케이스의 담당자만 고를 수 있다.
- 읽는 양을 제한하기 위해 목록은 최신 100건까지만 가져온다.
"""

from __future__ import annotations

import streamlit as st

from app.components.case_picker import SELECTED_CASE_KEY
from app.components.session import get_actor
from app.core.case_filter import KST, UNASSIGNED, CaseFilterError, filter_cases, registered_on
from app.services.cases import (
    EXAM_TYPES,
    STATUS_LABELS,
    CaseError,
    assignee_candidates,
    exam_label,
    find_case,
    list_visible_cases,
    people_emails,
    status_label,
)
from app.services.firebase_client import get_repo_or_stop
from app.services.permissions import ADMIN, PermissionDenied, list_scope, role_of
from app.services.repo import DEFAULT_LIST_LIMIT, STATUSES

# 사이드바 메뉴 이름(streamlit_app.py의 ROUTES와 같아야 한다. tests/test_case_pages.py가 확인한다)
VIEWER_PAGE = "상세·뷰어"
_TABLE_KEY = "case_table"
_TABLE_IDS_KEY = "case_table_ids"


def open_case(case_id: str) -> None:
    """케이스를 고르고 상세·뷰어 메뉴로 이동하게 한다. 위젯 콜백에서 부른다(사이드바가 그려지기 전)."""
    st.session_state[SELECTED_CASE_KEY] = case_id
    st.session_state["current_page"] = VIEWER_PAGE


def _on_table_select() -> None:
    rows = st.session_state[_TABLE_KEY].selection.rows
    ids = st.session_state.get(_TABLE_IDS_KEY, [])
    if rows and rows[0] < len(ids):
        open_case(ids[rows[0]])


def render_case_page() -> None:
    st.title("케이스 목록", anchor=False)
    st.caption("케이스를 검색하고 상태별로 확인합니다. 행을 고르면 상세·뷰어로 이동합니다.")

    actor = get_actor()
    if actor is None:
        st.warning("로그인 정보가 없습니다.")
        return
    try:
        list_scope(actor)
    except PermissionDenied as err:
        st.warning(err.message)
        return
    repo = get_repo_or_stop()

    # ---- 검색 조건 (담당자 필터는 읽은 케이스를 보고 후보를 만들므로 읽은 뒤에 그린다)
    filters = st.container(border=True, key="card-case-filters")  # 흰 카드 (app/components/theme.py)
    case_id = filters.text_input("케이스 ID", placeholder="ID를 입력하면 그 케이스만 찾습니다")
    col1, col2, col3, col4 = filters.columns(4)
    exam_type = col1.selectbox("검사 구분", [None, *EXAM_TYPES], format_func=lambda v: "전체" if v is None else exam_label(v))
    status = col2.selectbox("상태", [None, *STATUSES], format_func=lambda v: "전체" if v is None else STATUS_LABELS[v])

    # ---- 읽기
    by_id = bool(case_id.strip())
    try:
        if by_id:
            found = find_case(repo, actor, case_id)
            raw = [found] if found else []
        else:
            raw = list_visible_cases(repo, actor, status=status)
        # 이메일은 보이는 케이스의 사람만 읽는다. 담당자 후보(전체 검토자)는 관리자에게만 보여 준다.
        emails = people_emails(repo, actor, raw)
        candidates = assignee_candidates(repo, actor) if role_of(actor) == ADMIN else []
    except (PermissionDenied, CaseError) as err:
        st.error(err.message)
        return
    emails.update({u.uid: u.email for u in candidates})
    assignee_ids = list(dict.fromkeys([u.uid for u in candidates] + [c.assignee_uid for c in raw if c.assignee_uid]))

    assignee = col3.selectbox(
        "담당자",
        [None, UNASSIGNED, *assignee_ids],
        format_func=lambda v: "전체" if v is None else "미배정" if v == UNASSIGNED else emails.get(v, v),
    )
    days = col4.date_input("등록일 기간", value=(), format="YYYY-MM-DD")
    date_from = days[0] if len(days) >= 1 else None
    date_to = days[1] if len(days) >= 2 else None

    if by_id:
        st.caption("케이스 ID로 찾을 때는 다른 조건을 보지 않습니다.")
        cases = raw
    else:
        try:
            cases = filter_cases(raw, exam_type=exam_type, assignee=assignee, date_from=date_from, date_to=date_to)
        except CaseFilterError as err:
            st.error(err.message)
            return
    raw_count = len(raw)

    if not cases:
        st.info("조건에 맞는 케이스가 없습니다.")
        return
    if raw_count >= DEFAULT_LIST_LIMIT:
        st.caption(f"최근 등록한 {DEFAULT_LIST_LIMIT}건 안에서 찾은 결과입니다. 오래된 케이스는 케이스 ID로 찾아 주세요.")

    # ---- 표
    st.session_state[_TABLE_IDS_KEY] = [c.case_id for c in cases]
    table = st.container(border=True, key="card-case-table")
    table.dataframe(
        [
            {
                "케이스 ID": c.case_id,
                "검사 구분": exam_label(c.exam_type),
                "상태": status_label(c.status),
                "담당자": emails.get(c.assignee_uid, c.assignee_uid) if c.assignee_uid else "미배정",
                "등록자": emails.get(c.registrant_uid, c.registrant_uid),
                "등록일": registered_on(c).isoformat(),
            }
            for c in cases
        ],
        key=_TABLE_KEY,
        on_select=_on_table_select,
        selection_mode="single-row",
        hide_index=True,
        use_container_width=True,
    )
    table.caption(f"{len(cases)}건 · 등록일은 한국 시간 기준입니다({KST}).")
