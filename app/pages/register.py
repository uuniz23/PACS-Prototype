"""케이스 등록 화면: 모의 케이스 등록 + 케이스에 DICOM 영상 업로드.

화면은 입력을 받아 서비스(`cases.register_case`, `images.upload_image`)를 부르고 결과만 보여 준다.
권한 검사는 서비스가 한다. 여기서 폼을 숨기는 것은 편의일 뿐이다.
"""

from __future__ import annotations

from datetime import datetime

import streamlit as st

from app.components.session import get_actor
from app.components.storage_setup import get_storage_or_stop
from app.core.case_filter import KST, registered_on
from app.core.image_check import DUPLICATE, describe
from app.services.cases import EXAM_TYPES, CaseError, exam_label, list_visible_cases, register_case, status_label
from app.services.firebase_client import get_repo_or_stop
from app.services.images import ImageError, list_case_images, upload_image
from app.services.permissions import CASE_CREATE, IMAGE_UPLOAD, PermissionDenied, can
from app.services.storage import MB

_UPLOAD_CASE_KEY = "upload_case_id"  # 방금 등록한 케이스를 업로드 칸에서 미리 골라 두기 위한 값
_UPLOAD_ROUND_KEY = "upload_round"  # 업로드 성공 횟수. 파일 선택 칸을 비우는 데 쓴다
_LAST_UPLOAD_KEY = "last_upload_result"  # 다시 그린 화면에 업로드 결과를 한 번 보여 주기 위한 값


def render_register_page() -> None:
    st.title("케이스 등록", anchor=False)
    st.caption("모의 케이스를 등록하고 영상을 올립니다. 실제 환자 정보는 입력하지 않습니다.")

    actor = get_actor()
    if actor is None:
        st.warning("로그인 정보가 없습니다.")
        return
    repo = get_repo_or_stop()

    _render_register_form(repo, actor)
    st.divider()
    _render_upload(repo, actor)


def _render_register_form(repo, actor: dict) -> None:
    st.markdown("### 새 케이스")
    if not can(actor, CASE_CREATE):
        st.info("케이스 등록은 관리자와 등록자만 할 수 있습니다.")
        return

    with st.form("register_form"):
        exam_type = st.selectbox(
            "검사 구분",
            list(EXAM_TYPES),
            index=None,
            placeholder="검사 구분을 고르세요",
            format_func=exam_label,
        )
        st.caption(f"등록일: {datetime.now(KST):%Y-%m-%d} (저장할 때 자동으로 기록됩니다) · 케이스 ID는 자동으로 만들어집니다.")
        submitted = st.form_submit_button("등록", type="primary")

    if submitted:
        try:
            case = register_case(repo, actor, exam_type=exam_type)
        except (PermissionDenied, CaseError) as err:
            st.error(err.message)
        else:
            st.session_state[_UPLOAD_CASE_KEY] = case.case_id
            st.success(f"케이스를 등록했습니다. 상태: {status_label(case.status)}")
            st.code(case.case_id, language=None)


def _case_option_label(case) -> str:
    return f"{case.case_id[:8]}… · {exam_label(case.exam_type)} · {status_label(case.status)} · {registered_on(case)}"


def _render_upload(repo, actor: dict) -> None:
    st.markdown("### 영상 업로드")
    try:
        cases = [c for c in list_visible_cases(repo, actor) if can(actor, IMAGE_UPLOAD, c)]
    except PermissionDenied as err:
        st.info(err.message)
        return
    if not cases:
        st.info("영상을 올릴 수 있는 케이스가 없습니다. 먼저 케이스를 등록해 주세요.")
        return

    storage = get_storage_or_stop()
    ids = [c.case_id for c in cases]
    by_id = {c.case_id: c for c in cases}
    wanted = st.session_state.get(_UPLOAD_CASE_KEY)
    case_id = st.selectbox(
        "케이스",
        ids,
        index=ids.index(wanted) if wanted in ids else 0,
        format_func=lambda cid: _case_option_label(by_id[cid]),
    )
    # 업로드에 성공하면 번호를 올려 파일 선택 칸을 비운다(같은 파일을 실수로 두 번 올리지 않도록).
    round_no = st.session_state.get(_UPLOAD_ROUND_KEY, 0)
    uploaded = st.file_uploader(
        f"DICOM 파일 (.dcm, 최대 {storage.max_file_bytes / MB:g}MB)",
        type=["dcm"],
        key=f"upload_file_{case_id}_{round_no}",
    )
    if st.button("업로드", type="primary", disabled=uploaded is None) and uploaded is not None:
        try:
            result = upload_image(
                repo, storage, actor, case_id=case_id, filename=uploaded.name, data=uploaded.getvalue()
            )
        except (PermissionDenied, ImageError) as err:
            st.error(err.message)
        else:
            st.session_state[_LAST_UPLOAD_KEY] = result
            st.session_state[_UPLOAD_ROUND_KEY] = round_no + 1
            st.rerun()

    last = st.session_state.pop(_LAST_UPLOAD_KEY, None)
    if last is not None:
        _show_upload_result(last, by_id[case_id].exam_type if case_id in by_id else "")

    _show_case_images(repo, actor, case_id)


def _check_lines(codes, meta, exam_type: str, duplicates) -> list[str]:
    lines = []
    for code in codes:
        text = describe(code, meta, exam_type)
        if code == DUPLICATE and duplicates:
            text += " 먼저 올린 케이스: " + ", ".join(sorted({d.case_id[:8] + "…" for d in duplicates}))
        lines.append(f"- {text}")
    return lines


def _show_upload_result(result, exam_type: str) -> None:
    image, meta = result.image, result.meta
    st.success("영상을 올렸습니다.")
    codes = image.check_codes or ()
    if codes:
        st.warning(
            "**자동 점검에서 확인할 것이 있습니다.** 등록은 되었고, 케이스 목록에 '확인 필요'로 표시됩니다. "
            "검토 전에 확인해 주세요.\n\n" + "\n".join(_check_lines(codes, meta, exam_type, result.duplicates))
        )
    else:
        st.caption("자동 점검 통과: 촬영 방향, 촬영 부위, 모달리티, PixelSpacing, 중복 등록을 확인했습니다.")
    col1, col2, col3 = st.columns(3)
    col1.metric("크기", f"{image.size_bytes / 1024:,.1f} KB")
    col2.metric("영상 크기", f"{meta.columns} × {meta.rows}")
    col3.metric("촬영 방향", meta.view_position or "-")
    st.caption(f"sha256: `{image.sha256}`")
    # 환자 ID 등 개인 정보는 보여 주지 않는다.
    st.caption(
        f"Modality: {meta.modality or '-'} · 부위: {meta.body_part or '-'} · "
        f"Photometric: {meta.photometric_interpretation} · Bits stored: {meta.bits_stored or '-'}"
    )


def _show_case_images(repo, actor: dict, case_id: str) -> None:
    try:
        images = list_case_images(repo, actor, case_id)
    except (PermissionDenied, ImageError) as err:
        st.error(err.message)
        return
    st.markdown("#### 이 케이스의 영상")
    if not images:
        st.caption("아직 올린 영상이 없습니다.")
        return
    st.dataframe(
        [
            {
                "영상 ID": img.image_id,
                "크기(KB)": round(img.size_bytes / 1024, 1),
                "sha256": img.sha256[:16] + "…",
                "자동 점검": "점검 전" if img.check_codes is None else f"확인 필요 {len(img.check_codes)}" if img.check_codes else "통과",
                "올린 시간": img.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M"),
            }
            for img in images
        ],
        hide_index=True,
        use_container_width=True,
    )
