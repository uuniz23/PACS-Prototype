"""검토 화면: 상태 변경(T13) 아래에 메모와 리포트 영역을 둔다.

- 케이스는 `st.session_state["selected_case_id"]`(케이스 목록에서 고른 것)를 쓴다.
- 입력칸과 버튼은 권한이 있을 때만 보인다(편의). 최종 검사는 서비스 함수가 한다.
- 메모: 입력 → 저장 → 목록(최신 판, "수정됨" 표시, 이전 판 보기, 수정).
- 리포트: 처리 실행 고르기 → 소견 입력 → 미리보기 → 저장. 저장된 최신 판과 이전 판을 볼 수 있다.
"""

from __future__ import annotations

import streamlit as st

from app.components.session import get_actor
from app.core.case_filter import KST
from app.core.report import DISCLAIMER, VERDICTS
from app.services.cases import CaseError, get_visible_case
from app.services.firebase_client import get_repo_or_stop
from app.services.notes import (
    MAX_NOTE_CHARS,
    NOTE_KIND_LABELS,
    NoteError,
    author_emails,
    list_memo_threads,
    save_memo,
)
from app.services.permissions import NOTE_WRITE, STATUS_CHANGE, PermissionDenied, can
from app.services.report import (
    algorithm_label,
    build_report_draft,
    collect_report_runs,
    latest_report,
    save_report,
)

SELECTED_CASE_KEY = "selected_case_id"


def _when(value) -> str:
    return value.astimezone(KST).strftime("%Y-%m-%d %H:%M")


def render_review_page() -> None:
    st.title("검토", anchor=False)
    st.caption("검토 상태를 바꾸고 메모·리포트를 남깁니다.")

    actor = get_actor()
    if actor is None:
        st.warning("로그인 정보가 없습니다.")
        return
    case_id = st.session_state.get(SELECTED_CASE_KEY)
    if not case_id:
        st.info("케이스를 먼저 골라 주세요. 케이스 목록에서 행을 선택하면 이곳으로 이동합니다.")
        return

    repo = get_repo_or_stop()
    try:
        case = get_visible_case(repo, actor, case_id)
    except (PermissionDenied, CaseError) as err:
        st.error(err.message)
        return

    st.subheader(f"케이스 {case.case_id}")
    st.caption("상태 변경은 준비 중입니다. (T13)")  # 상태 변경 영역 자리

    tab_memo, tab_report = st.tabs(["메모", "리포트"])
    with tab_memo:
        _render_memos(repo, actor, case)
    with tab_report:
        _render_report(repo, actor, case)


# ---------------------------------------------------------------- 메모


def _render_memos(repo, actor, case) -> None:
    editing = st.session_state.get(f"editing-{case.case_id}")
    if can(actor, NOTE_WRITE, case):
        with st.form(f"memo-new-{case.case_id}", clear_on_submit=True):
            body = st.text_area("새 메모", max_chars=MAX_NOTE_CHARS, key=f"memo-body-{case.case_id}")
            if st.form_submit_button("메모 저장"):
                _submit_memo(repo, actor, case, body, None)
    else:
        st.caption("메모는 관리자, 담당 검토자, 케이스를 등록한 등록자만 쓸 수 있습니다.")

    try:
        threads = list_memo_threads(repo, actor, case.case_id)
    except (PermissionDenied, CaseError) as err:
        st.error(err.message)
        return
    if not threads:
        st.caption("아직 메모가 없습니다.")
        return
    emails = author_emails(repo, [v for t in threads for v in t.versions])
    for thread in threads:
        note = thread.latest
        who = emails.get(note.author_uid, note.author_uid)
        edited = " · 수정됨" if thread.edited else ""
        with st.container(border=True):
            st.caption(f"{NOTE_KIND_LABELS.get(note.kind, note.kind)} · {who} · {_when(note.created_at)}{edited}")
            if editing == note.note_id:
                with st.form(f"memo-edit-{note.note_id}"):
                    new_body = st.text_area("메모 수정", value=note.body, max_chars=MAX_NOTE_CHARS)
                    save, cancel = st.columns(2)
                    if save.form_submit_button("수정 저장"):
                        _submit_memo(repo, actor, case, new_body, note.note_id)
                    if cancel.form_submit_button("취소"):
                        st.session_state.pop(f"editing-{case.case_id}", None)
                        st.rerun()
            else:
                st.text(note.body)
                if note.kind == "memo" and can(actor, NOTE_WRITE, case):
                    if st.button("수정", key=f"edit-{note.note_id}"):
                        st.session_state[f"editing-{case.case_id}"] = note.note_id
                        st.rerun()
            if thread.edited:
                with st.expander(f"이전 판 보기 ({len(thread.previous)}개)"):
                    for old in reversed(thread.previous):
                        st.caption(f"{emails.get(old.author_uid, old.author_uid)} · {_when(old.created_at)}")
                        st.text(old.body)


def _submit_memo(repo, actor, case, body, replaces) -> None:
    try:
        save_memo(repo, actor, case.case_id, body, replaces_note_id=replaces)
    except (NoteError, PermissionDenied, CaseError) as err:
        st.error(err.message)
        return
    st.session_state.pop(f"editing-{case.case_id}", None)
    st.rerun()


# ---------------------------------------------------------------- 리포트


def _render_report(repo, actor, case) -> None:
    st.caption(DISCLAIMER)
    can_write = can(actor, STATUS_CHANGE, case)
    try:
        thread = latest_report(repo, actor, case.case_id)
    except (PermissionDenied, CaseError) as err:
        st.error(err.message)
        return

    if thread is None:
        st.info("아직 리포트가 없습니다. 리포트를 작성해야 케이스를 완료할 수 있습니다.")
    else:
        note = thread.latest
        emails = author_emails(repo, list(thread.versions))
        st.caption(f"최신 판 · {emails.get(note.author_uid, note.author_uid)} · {_when(note.created_at)}")
        st.markdown(note.body)
        st.download_button("리포트 내려받기 (.md)", note.body, file_name=f"report-{case.case_id}.md", mime="text/markdown")
        if thread.edited:
            with st.expander(f"이전 판 보기 ({len(thread.previous)}개)"):
                for old in reversed(thread.previous):
                    st.caption(f"{emails.get(old.author_uid, old.author_uid)} · {_when(old.created_at)}")
                    st.markdown(old.body)

    if not can_write:
        st.caption("리포트는 관리자와 담당 검토자만 쓸 수 있습니다.")
        return

    st.markdown("#### 리포트 작성" if thread is None else "#### 리포트 다시 쓰기 (새 판으로 저장)")
    try:
        sources = collect_report_runs(repo, actor, case.case_id)  # 한 번만 읽고 목록·미리보기에 같이 쓴다
    except (PermissionDenied, CaseError) as err:
        st.error(err.message)
        return
    names = {
        r.run_id: f"{label} · {algorithm_label(r.algorithm)} {r.version} · {_when(r.created_at)}" for label, r in sources.processing
    }
    if names:
        run_ids = st.multiselect(
            "리포트에 넣을 처리 실행 (기본은 전부)", list(names), default=list(names), format_func=names.get,
            key=f"report-runs-{case.case_id}", placeholder="처리 실행을 고르세요",
        )
    else:  # 빈 목록이면 Streamlit이 영어 안내(No options to select)를 보여 주므로 위젯 대신 안내문을 쓴다
        run_ids = []
        st.caption("영상 처리 실행 기록이 없습니다. 리포트의 처리 이력 칸은 비어 있게 됩니다.")
    verdict = st.selectbox("검토자 판정", list(VERDICTS), format_func=VERDICTS.get, key=f"report-verdict-{case.case_id}")
    opinion = st.text_area("소견", max_chars=MAX_NOTE_CHARS, key=f"report-opinion-{case.case_id}")
    try:
        draft = build_report_draft(
            repo, actor, case.case_id, run_ids=run_ids, verdict=verdict, opinion=opinion, sources=sources
        )
    except (NoteError, PermissionDenied, CaseError) as err:
        st.error(err.message)
        return
    with st.expander("미리보기", expanded=True):
        st.markdown(draft.body)
    if st.button("리포트 저장", key=f"report-save-{case.case_id}"):
        try:
            save_report(repo, actor, case.case_id, run_ids=run_ids, verdict=verdict, opinion=opinion)
        except (NoteError, PermissionDenied, CaseError) as err:
            st.error(err.message)
            return
        st.rerun()
