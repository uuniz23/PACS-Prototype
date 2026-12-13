"""케이스 목록 화면: 역할별 범위의 케이스를 검색·필터하고, 행을 고르면 상세·뷰어로 이동한다.

- 범위: 관리자 전체 / 검토자 내 담당 / 등록자 내가 등록한 것 (`cases.list_visible_cases`)
- 상태 필터는 Repo 질의로, 검사 구분·담당자·등록일은 받아온 목록을 `core.case_filter`로 거른다.
- 케이스 ID를 입력하면 그 한 건만 읽는다(`cases.find_case`, 볼 권한도 확인).
- 사용자 정보는 서비스로만 읽는다: 이메일은 보이는 케이스의 사람만(`people_emails`),
  담당자 필터의 전체 검토자 후보는 관리자만(`assignee_candidates`). 나머지 역할은 보이는 케이스의 담당자만 고를 수 있다.
- 읽는 양을 제한하기 위해 목록은 최신 100건까지만 가져온다.
- 등록 영상 자동 점검(특화 기능 2): 점검에서 문제가 나온 영상이 있는 케이스는 "자동 점검" 열에 "확인 필요 n"으로
  보이고, "확인 필요만" 필터로 모아 볼 수 있다(문제 영상 질의 한 번). 관리자는 점검 기능 전에 올린 영상을 점검할 수 있다.
"""

from __future__ import annotations

import streamlit as st

from app.components.case_picker import SELECTED_CASE_KEY
from app.components.session import get_actor
from app.components.storage_setup import get_storage_or_stop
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
from app.services.case_admin import MAX_REASON_CHARS, CaseAdminError, delete_case, list_deletions
from app.services.images import flagged_case_counts, recheck_unchecked_images
from app.services.permissions import ADMIN, CASE_DELETE, IMAGE_RECHECK, PermissionDenied, can, list_scope, role_of
from app.services.repo import DEFAULT_LIST_LIMIT, STATUSES

# 사이드바 메뉴 이름(streamlit_app.py의 ROUTES와 같아야 한다. tests/test_case_pages.py가 확인한다)
VIEWER_PAGE = "상세·뷰어"
_TABLE_KEY = "case_table"
_TABLE_IDS_KEY = "case_table_ids"
_DELETE_FLASH_KEY = "case_delete_flash"  # 삭제 후 다시 그릴 때 보여 줄 안내 (성공 문장, 파일 문제)
_RECHECK_FLASH_KEY = "case_recheck_flash"  # 다시 점검 후 보여 줄 안내

# 삭제 기록에 보여 줄 이름(지운 문서·파일 수)
_COUNT_LABELS = {
    "images": "영상", "annotations": "박스", "measurements": "측정", "runs": "처리·AI 기록",
    "notes": "메모·리포트", "history": "상태 이력", "files": "파일",
}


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
    only_flagged = filters.toggle("자동 점검에서 확인이 필요한 케이스만", key="case_only_flagged")
    try:
        flagged = flagged_case_counts(repo)
    except Exception:  # 점검 표시는 보조 정보라, 읽지 못해도 목록은 보여 준다
        flagged = {}
        st.caption("자동 점검 결과를 읽지 못했습니다. 목록은 그대로 볼 수 있습니다.")

    if by_id:
        st.caption("케이스 ID로 찾을 때는 다른 조건을 보지 않습니다.")
        cases = raw
    else:
        try:
            cases = filter_cases(raw, exam_type=exam_type, assignee=assignee, date_from=date_from, date_to=date_to)
        except CaseFilterError as err:
            st.error(err.message)
            return
    if only_flagged:
        cases = [c for c in cases if flagged.get(c.case_id)]
    raw_count = len(raw)

    if not cases:
        st.info("조건에 맞는 케이스가 없습니다.")
        _render_admin_tools(repo, actor, [], emails)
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
                "자동 점검": f"확인 필요 {flagged[c.case_id]}" if flagged.get(c.case_id) else "",
            }
            for c in cases
        ],
        key=_TABLE_KEY,
        on_select=_on_table_select,
        selection_mode="single-row",
        hide_index=True,
        use_container_width=True,
    )
    table.caption(
        f"{len(cases)}건 · 등록일은 한국 시간 기준입니다({KST}). "
        "자동 점검: 촬영 방향·부위·모달리티·PixelSpacing·중복 등록 중 확인이 필요한 영상 수"
    )
    _render_recheck_tool(repo, actor, cases)
    _render_admin_tools(repo, actor, cases, emails)


def _render_recheck_tool(repo, actor, cases) -> None:
    """관리자: 점검 기능이 생기기 전에 올린 영상을 점검해 결과를 저장한다(지금 목록에 보이는 케이스만)."""
    if not can(actor, IMAGE_RECHECK):
        return
    flash = st.session_state.pop(_RECHECK_FLASH_KEY, None)
    with st.expander("관리자: 점검 전 영상 점검", expanded=bool(flash)):
        if flash:
            st.success(flash)
        st.caption(
            "자동 점검 기능이 생기기 전에 올린 영상을 점검합니다. 이미 점검한 영상은 건너뜁니다. "
            "영상 파일이 이 서버에 있어야 점검할 수 있습니다."
        )
        if st.button("목록의 케이스 점검하기", key="case_recheck", disabled=not cases):
            try:
                result = recheck_unchecked_images(repo, get_storage_or_stop(), actor, cases)
            except PermissionDenied as err:
                st.error(err.message)
                return
            message = f"영상 {result.checked}장을 점검했습니다(확인 필요 {result.flagged}장)."
            if result.missing:
                message += f" 파일이 이 서버에 없어 {len(result.missing)}장은 점검하지 못했습니다."
            st.session_state[_RECHECK_FLASH_KEY] = message
            st.rerun()


# ---------------------------------------------------------------- 관리자: 케이스 삭제


def _counts_text(counts: dict[str, int]) -> str:
    return ", ".join(f"{_COUNT_LABELS.get(k, k)} {v}" for k, v in counts.items())


def _render_admin_tools(repo, actor, cases, emails) -> None:
    """관리자에게만 보인다. 지금 목록에 보이는 케이스 중 하나를 골라 지우고, 최근 삭제 기록을 보여 준다."""
    if not can(actor, CASE_DELETE):
        return
    flash = st.session_state.pop(_DELETE_FLASH_KEY, None)
    with st.expander("관리자: 케이스 삭제", expanded=bool(flash)):
        if flash:
            st.success(flash["message"])
            if flash.get("file_error"):
                st.warning(f"기록은 모두 지웠지만 영상 파일을 지우지 못했습니다: {flash['file_error']}")
        st.caption(
            "케이스를 지우면 영상 파일, 박스, 측정, 처리·AI 기록, 메모·리포트, 상태 이력이 모두 지워지고 되돌릴 수 없습니다. "
            "누가 언제 왜 지웠는지는 아래 삭제 기록에 남습니다."
        )
        if cases:
            with st.form("case-delete", clear_on_submit=True):
                target = st.selectbox(
                    "지울 케이스",
                    [c.case_id for c in cases],
                    index=None,
                    placeholder="목록에 보이는 케이스 중에서 고르세요",
                    format_func=lambda cid: f"{cid} · " + next(
                        f"{exam_label(c.exam_type)} · {status_label(c.status)} · {registered_on(c).isoformat()}"
                        for c in cases if c.case_id == cid
                    ),
                )
                confirm = st.text_input("확인을 위해 지울 케이스 ID를 그대로 입력하세요")
                reason = st.text_input("삭제 사유", max_chars=MAX_REASON_CHARS, placeholder="예: 시연 전 테스트 데이터 정리")
                submitted = st.form_submit_button("케이스 삭제", type="primary")
            if submitted:
                if target is None:
                    st.error("지울 케이스를 골라 주세요.")
                else:
                    try:
                        result = delete_case(
                            repo, get_storage_or_stop(), actor, target, confirm_id=confirm, reason=reason
                        )
                    except (CaseAdminError, PermissionDenied) as err:
                        st.error(err.message)
                    else:
                        if st.session_state.get(SELECTED_CASE_KEY) == target:
                            st.session_state.pop(SELECTED_CASE_KEY, None)  # 다른 화면이 지운 케이스를 열지 않게
                        st.session_state[_DELETE_FLASH_KEY] = {
                            "message": f"케이스 {target}을(를) 삭제했습니다. ({_counts_text(result.record.counts)})",
                            "file_error": result.file_error,
                        }
                        st.rerun()

        st.markdown("**최근 삭제 기록**")
        try:
            records = list_deletions(repo, actor, limit=20)
        except PermissionDenied as err:
            st.error(err.message)
            return
        if not records:
            st.caption("아직 삭제한 케이스가 없습니다.")
            return
        who = dict(emails)
        for uid in {r.actor_uid for r in records} - who.keys():
            user = repo.get_user(uid)
            if user is not None:
                who[uid] = user.email
        st.dataframe(
            [
                {
                    "삭제 시간": r.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
                    "케이스 ID": r.case_id,
                    "검사 구분": exam_label(r.exam_type),
                    "삭제 전 상태": status_label(r.status),
                    "사유": r.reason,
                    "삭제한 사람": who.get(r.actor_uid, r.actor_uid),
                    "함께 지운 것": _counts_text(r.counts),
                }
                for r in records
            ],
            hide_index=True,
            use_container_width=True,
        )
