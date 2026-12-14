"""검토 화면: 상태 변경(배정·검토 시작·완료·보완 요청·재제출·재열기) 아래에 메모와 리포트 영역을 둔다.

- 케이스는 `st.session_state["selected_case_id"]`(케이스 목록에서 고른 것)를 쓰고, ID를 직접 입력할 수도 있다.
- 입력칸과 버튼은 권한이 있을 때만 보인다(편의). 최종 검사는 서비스 함수가 한다.
- 상태 변경: 상태·담당자·판정을 보여 주고, 상태 규칙과 역할을 모두 만족하는 동작만 버튼으로 보여 준다
  (`review.allowed_actions`). 동작마다 필요한 입력(담당 검토자, 사유, 보완 메모)을 받는다.
  완료에는 입력이 없다. 최신 리포트 판정을 보여 주고, 완료하면 그 판정이 케이스 판정이 된다.
  성공하면 다시 그려 바뀐 상태를 바로 보여 주고, 실패하면 이유(권한, 전이, 조건, 충돌)를 보여 준다.
- 메모: 입력 → 저장 → 목록(최신 판, "수정됨" 표시, 이전 판 보기, 수정).
- 리포트: 처리 실행 고르기 → 소견 입력 → 미리보기 → 저장. 저장된 최신 판과 이전 판을 볼 수 있다.
"""

from __future__ import annotations

import streamlit as st

from app.components.case_picker import pick_case_id
from app.components.session import get_actor
from app.core.case_filter import KST
from app.core.report import DISCLAIMER, VERDICTS
from app.core.state_machine import (
    ASSIGN,
    COMPLETE,
    EVENT_LABELS,
    REOPEN,
    REQUEST_REVISION,
    RESUBMIT,
    VERDICT_LABELS,
    TransitionError,
)
from app.core.state_machine import VERDICTS as CASE_VERDICTS
from app.services.repo import STATUS_COMPLETED
from app.services.cases import CaseError, assignee_candidates, get_visible_case, people_emails, status_label
from app.services.firebase_client import get_repo_or_stop
from app.services.notes import (
    MAX_NOTE_CHARS,
    NOTE_KIND_LABELS,
    NoteError,
    author_emails,
    list_memo_threads,
    save_memo,
)
from app.services.permissions import NOTE_WRITE, STATUS_CHANGE, PermissionDenied, can, list_scope
from app.services.report import (
    algorithm_label,
    build_report_draft,
    collect_report_runs,
    latest_report,
    latest_report_verdict,
    save_report,
)
from app.services.review import ReviewError, allowed_actions, change_case_status

HISTORY_PAGE = "이력"  # streamlit_app.py의 ROUTES와 같아야 한다(tests/test_review_pages.py가 확인)
_FLASH_KEY = "review_flash"


def _when(value) -> str:
    return value.astimezone(KST).strftime("%Y-%m-%d %H:%M")


def render_review_page() -> None:
    st.title("검토", anchor=False)
    st.caption("검토 상태를 바꾸고 메모·리포트를 남깁니다.")

    actor = get_actor()
    if actor is None:
        st.warning("로그인 정보가 없습니다.")
        return
    try:
        list_scope(actor)
    except PermissionDenied as err:
        st.warning(err.message)
        return
    case_id = pick_case_id("review_case_id")
    if not case_id:
        st.info("케이스를 먼저 골라 주세요. 케이스 목록에서 행을 선택하거나 케이스 ID를 입력하세요.")
        return

    repo = get_repo_or_stop()
    try:
        case = get_visible_case(repo, actor, case_id)
    except (PermissionDenied, CaseError) as err:
        st.error(err.message)
        return

    _render_status(repo, actor, case)

    tab_memo, tab_report = st.tabs(["메모", "리포트"])
    with tab_memo:
        _render_memos(repo, actor, case)
    with tab_report:
        _render_report(repo, actor, case)


# ---------------------------------------------------------------- 상태 변경


def _go_history() -> None:
    st.session_state["current_page"] = HISTORY_PAGE


def _render_status(repo, actor, case) -> None:
    try:
        emails = people_emails(repo, actor, [case])
    except PermissionDenied as err:
        st.error(err.message)
        return
    flash = st.session_state.pop(_FLASH_KEY, None)
    if flash:
        st.success(flash)

    col1, col2, col3 = st.columns(3)
    col1.metric("상태", status_label(case.status))
    col2.metric("담당자", emails.get(case.assignee_uid, case.assignee_uid) if case.assignee_uid else "미배정")
    col3.metric("판정", VERDICT_LABELS.get(case.verdict, case.verdict) if case.verdict else "없음")
    if case.verdict and case.status != STATUS_COMPLETED:
        st.caption("이전 완료 때 저장된 판정입니다. 다시 완료하면 그때의 최신 리포트 판정으로 바뀝니다.")
    st.caption(f"케이스 ID: {case.case_id} · 등록자: {emails.get(case.registrant_uid, case.registrant_uid)}")
    st.button("이 케이스의 이력 보기", icon=":material/history:", on_click=_go_history)

    actions = allowed_actions(actor, case)
    with st.expander("상태 변경", expanded=bool(actions)):
        if not actions:
            st.caption("지금 상태에서 내가 할 수 있는 상태 변경이 없습니다.")
        for action in actions:
            _action_form(repo, actor, case, action)


def _action_form(repo, actor, case, action: str) -> None:
    """동작 하나의 입력칸과 버튼. 성공하면 안내문을 남기고 다시 그린다."""
    label = EVENT_LABELS[action]
    with st.form(f"status-{action}-{case.case_id}", border=True):
        st.markdown(f"**{label}**")
        kwargs = {}
        if action == ASSIGN:
            candidates = assignee_candidates(repo, actor)
            emails = {u.uid: u.email for u in candidates}
            kwargs["assignee_uid"] = st.selectbox(
                "담당 검토자", list(emails), index=None, format_func=lambda uid: emails.get(uid, uid),
                placeholder="검토자를 고르세요",
            )
            if not candidates:
                st.caption("검토자 역할인 사용자가 없습니다. 사용자 메뉴에서 역할을 먼저 지정해 주세요.")
        elif action == COMPLETE:
            _show_report_verdict(repo, case)
        elif action in (REQUEST_REVISION, REOPEN):
            kwargs["reason"] = st.text_area("사유", placeholder="사유를 적어 주세요(필수)")
        elif action == RESUBMIT:
            kwargs["note"] = st.text_area(
                "보완 내용 메모", max_chars=MAX_NOTE_CHARS, placeholder="무엇을 보완했는지 적어 주세요(필수)"
            )
        submitted = st.form_submit_button(label)

    if submitted:
        try:
            updated = change_case_status(repo, actor, case.case_id, action, **kwargs)
        except (PermissionDenied, TransitionError, ReviewError) as err:
            st.error(err.message)
            return
        st.session_state[_FLASH_KEY] = f"'{label}' 완료: 지금 상태는 '{status_label(updated.status)}'입니다."
        st.rerun()


def _show_report_verdict(repo, case) -> None:
    """완료 폼: 완료하면 케이스 판정이 될 최신 리포트 판정을 미리 보여 준다(최종 검사는 서비스가 한다)."""
    verdict = latest_report_verdict(repo, case.case_id)
    if verdict is None:
        st.warning("리포트가 아직 없습니다. 아래 리포트 탭에서 리포트를 먼저 저장해 주세요.")
    elif verdict in CASE_VERDICTS:
        st.info(f"최신 리포트 판정: **{VERDICT_LABELS[verdict]}** · 완료하면 이 판정이 케이스 판정으로 저장됩니다.")
    else:
        st.warning(
            f"최신 리포트 판정이 '{VERDICTS.get(verdict, '미정')}'이라 완료할 수 없습니다. "
            "리포트를 정상 소견 또는 이상 소견 의심으로 다시 저장해 주세요."
        )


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
