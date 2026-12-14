"""이력 화면: 선택한 케이스의 상태 변경 기록(history)을 시간순 표로 본다.

- 열: 시간(한국 시간), 동작, 이전 상태 → 이후 상태, 실행자, 사유, 판정. 상태·동작·판정은 한국어로 보여 준다.
- 처음에는 최근 20건만 보여 주고 "더 보기"를 누를 때마다 20건씩 더 보여 준다.
- 케이스를 볼 권한이 없으면 보여 주지 않는다(목록 조회와 같은 기준, `review.case_history`).
- 영상 처리·AI 추론 기록(runs)은 이 화면이 아니라 상세·뷰어 아래의 "처리 이력"에서 영상별로 본다.
"""

from __future__ import annotations

import streamlit as st

from app.components.case_picker import pick_case_id
from app.components.session import get_actor
from app.core.case_filter import KST
from app.core.state_machine import EVENT_LABELS, VERDICT_LABELS
from app.services.cases import status_label
from app.services.firebase_client import get_repo_or_stop
from app.services.permissions import PermissionDenied, list_scope
from app.services.review import HISTORY_PAGE_SIZE, ReviewError, case_history

_LIMIT_KEY = "history_limit"  # {"case_id": ..., "limit": ...}


def _limit_for(case_id: str) -> int:
    saved = st.session_state.get(_LIMIT_KEY)
    if not saved or saved["case_id"] != case_id:  # 다른 케이스를 고르면 처음부터
        saved = {"case_id": case_id, "limit": HISTORY_PAGE_SIZE}
        st.session_state[_LIMIT_KEY] = saved
    return saved["limit"]


def _show_more() -> None:
    st.session_state[_LIMIT_KEY]["limit"] += HISTORY_PAGE_SIZE


def render_history_page() -> None:
    st.title("이력", anchor=False)
    st.caption("케이스의 상태 변경 기록을 시간순으로 봅니다.")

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

    case_id = pick_case_id("history_case_id")
    if not case_id:
        st.info("케이스 목록에서 케이스를 고르거나 케이스 ID를 입력해 주세요.")
        return
    try:
        page = case_history(repo, actor, case_id, limit=_limit_for(case_id))
    except (PermissionDenied, ReviewError) as err:
        st.error(err.message)
        return

    st.dataframe(
        [
            {
                "시간": h.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
                "동작": EVENT_LABELS.get(h.event, h.event),
                "상태 변화": f"{status_label(h.from_status) if h.from_status else '—'} → {status_label(h.to_status)}",
                "실행자": page.emails.get(h.actor_uid, h.actor_uid),
                "사유·메모": h.reason or "",
                "판정": VERDICT_LABELS.get(h.verdict, h.verdict) if h.verdict else "",
            }
            for h in page.entries
        ],
        hide_index=True,
        use_container_width=True,
    )
    st.caption(f"전체 {page.total}건 중 최근 {len(page.entries)}건 · 시간은 한국 시간 기준입니다.")
    if page.has_more:
        st.button("더 보기", on_click=_show_more)
