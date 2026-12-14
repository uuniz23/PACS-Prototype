"""상세·뷰어 화면: PACS식 뷰어. 도구 막대(측정 모드, 밝기·대비, 확대, 보기 필터) → 영상 창 → 상태 줄,
오른쪽에 영상 정보·AI 참고 의견·측정·정답 박스 카드, 아래에 처리 이력.

- 영상 창 네 모서리에 PACS처럼 정보 글자(케이스, 모달리티·촬영 방향, W/L, 필터, 확대, 크기, 간격, AI)를 쓴다.
  OpenCV 글꼴이 한글을 못 그려 영어로 쓴다. 환자 ID는 보이지 않는다.
- 보기 필터: 원본 / 선명하게(CLAHE) / 잡음 줄이기(Median) / 윤곽 나누기(Otsu). 고르면 처리를 실행해(같은 조건이면
  기존 결과) 결과를 영상 창에 보여 주고 처리 이력에 남긴다. 파라미터는 "세부 설정"에 접어 두고,
  "원본과 나란히 비교"(안내문 이미지 뷰어 기준)와 "정답 박스 보이기"는 도구 막대에 둔다.

- 케이스는 `st.session_state["selected_case_id"]`(케이스 목록에서 고른 것)를 쓴다.
- 박스는 데이터의 정답 표시이며 AI 결과가 아니다. AI 추론 결과(모델의 추정)는 오른쪽의 별도 영역에 나온다.
- AI 모델은 st.cache_resource로 서버에서 한 번만 불러온다. 불러오기에 실패하면 캐시되지 않아 설치 후 다시 시도할 수 있다.
- 측정(거리·넓이·ROI): 영상 위 도구 줄에서 모드를 고르고 영상을 두 번 클릭한다(거리는 시작점→끝점,
  넓이는 사각형의 두 모서리). 넓이 모드의 사각형은 ROI이기도 해서 평균·표준편차·최소·최대를 바로 보여 주고,
  영상 처리 실행 때 영역으로 넘길 수 있다. 클릭은 streamlit-image-coordinates 부품으로 받고, 확대·이동·칸 너비를
  반영해 원본 픽셀 좌표로 바꾼다(`core.viewer.click_to_original`). 좌표를 숫자로 고치는 칸도 접어서 남겨 둔다.
  저장값(좌표·값·단위)을 그대로 보여 주고 다시 계산하지 않는다.
  영상 위에는 분홍색(거리는 선, 넓이는 점선 사각형)으로 겹쳐 그린다. 정답 박스(노란 실선)와 섞이지 않는다.
- 박스(정답 표시): 도구 막대의 "박스" 모드에서 측정처럼 두 모서리를 클릭해 그리고, 라벨은 고정 목록(BOX_LABELS)에서
  고른다. 오른쪽 정답 박스 카드에서 박스를 골라 "다시 그리기"(그 박스를 고침)·"박스 삭제"를 한다. 실제 판독·라벨링
  도구(OHIF, RSNA 라벨링에 쓴 MD.ai)처럼 영상 위에서 그리고 옆 목록에서 라벨·삭제를 다루는 방식이다.
  (streamlit-drawable-canvas는 최신 Streamlit과 맞지 않아 쓰지 않는다.)
- 확대·축소: Streamlit은 칸보다 큰 영상을 칸 너비로 줄이므로, 확대하면 원본의 일부를 잘라 같은 너비로 그린다
  (`core.viewer.view_window` → `render_view`). 보이는 위치는 가로·세로 위치 슬라이더로 옮긴다.
- 고른 영상은 위젯 밖 키(viewer-image-<case_id>)에도 저장해, 다른 화면에 다녀와도 그대로 남는다.
- ROI 통계 기준: 원본 픽셀 값(rescale 적용, windowing 전).
- 캐시: 파일 읽기와 windowing 결과를 (image_id, sha256, ...)를 키로 캐시한다. 권한 검사는 캐시 밖에서 매번 한다.
"""

from __future__ import annotations

from functools import partial

import streamlit as st

from app.ai import classifier
from app.components.session import get_actor
from app.components.storage_setup import get_storage_or_stop
from app.core.annotations import Box
from app.core.case_filter import KST
from app.core.dicom import DicomImage, DicomReadError, load_dicom
from app.core.roi import RoiError, roi_stats
from app.core.measure import (
    KIND_AREA,
    KIND_DISTANCE,
    KIND_LABELS as MEASURE_KIND_LABELS,
    NO_SPACING_NOTICE,
    MeasureError,
    format_measurement,
    measure_area,
    measure_distance,
)
from app.core.viewer import (
    MAX_ZOOM,
    MIN_ZOOM,
    MeasureOverlay,
    ViewWindow,
    click_to_original,
    draw_corner_text,
    measure_click,
    render_view,
    roi_from_rect,
    stats_to_dict,
    view_window,
)
from app.core.windowing import WindowingError, apply_window, default_window
from app.services.ai_inference import DISCLAIMER as AI_DISCLAIMER
from app.services.ai_inference import (
    NO_PACKAGE,
    NO_WEIGHTS,
    AIInferenceError,
    describe_ai_run,
    get_ai_run,
    latest_ai_run,
    run_ai_inference,
)
from app.services.annotations import (
    AnnotationEditError,
    add_box,
    delete_box,
    list_image_annotations,
    update_box,
)
from app.services.cases import CaseError, exam_label, get_visible_case, status_label
from app.services.firebase_client import get_repo_or_stop
from app.core.image_check import DUPLICATE, describe
from app.services.images import ImageError, image_checks, list_case_images, load_stored_image
from app.services.measurements import (
    MeasurementEditError,
    add_area,
    add_distance,
    delete_image_measurement,
    list_image_measurements,
)
from app.services.permissions import AI_INFER, ANNOTATION_EDIT, RUN_EXECUTE, PermissionDenied, can
from app.services.processing import (
    ALGORITHM_LABELS,
    CLAHE,
    KIND_LABELS,
    MEDIAN,
    OTSU,
    ProcessingError,
    list_image_runs,
    load_run_result,
    run_actor_emails,
    run_processing,
)
from app.services.repo import (
    RUN_KIND_AI,
    RUN_KIND_IMAGE,
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_RECEIVED,
)

try:  # 클릭 측정 부품. 아직 설치하지 않은 PC에서도 화면은 열리고, 좌표 입력으로 측정할 수 있다.
    from streamlit_image_coordinates import streamlit_image_coordinates as _click_image
except ImportError:  # pragma: no cover - 설치 여부에 따라 다르다
    _click_image = None

SELECTED_CASE_KEY = "selected_case_id"
KIND_BOX = "box"  # 도구 막대의 박스 모드(측정이 아니라 정답 박스를 그린다)
TOOL_LABELS = {KIND_DISTANCE: "거리", KIND_AREA: "넓이·ROI", KIND_BOX: "박스"}
# 박스 라벨은 고정 목록에서 고른다(오타 방지). RSNA 정답 라벨은 폐 음영(Lung Opacity) 하나다.
BOX_LABELS = ["lung opacity"]

# 보기 필터: 원본 / 처리 알고리즘. 고르면 처리를 실행해(같은 조건이면 기존 결과) 영상 창에 결과를 보여 주고 이력에 남는다.
ORIGINAL = "original"
FILTERS = [ORIGINAL, CLAHE, MEDIAN, OTSU]
FILTER_LABELS = {ORIGINAL: "원본", CLAHE: "선명하게 · CLAHE", MEDIAN: "잡음 줄이기 · Median", OTSU: "윤곽 나누기 · Otsu"}
FILTER_CORNER = {ORIGINAL: "None", CLAHE: "CLAHE", MEDIAN: "Median", OTSU: "Otsu"}
_STATUS_COLORS = {
    STATUS_RECEIVED: "blue", STATUS_ASSIGNED: "violet", STATUS_IN_REVIEW: "orange",
    STATUS_NEEDS_REVISION: "red", STATUS_COMPLETED: "green",
}
_CACHE_SECONDS = 600


# ---------------------------------------------------------------- 캐시
# 키에 image_id와 sha256을 넣어 다른 영상·바뀐 파일의 결과가 섞이지 않게 한다.
# 밑줄로 시작하는 인자는 키에서 빠진다(저장소·사용자 객체). 권한은 호출하기 전에 이미 검사했다.


@st.cache_data(show_spinner=False, ttl=_CACHE_SECONDS, max_entries=8)
def _cached_original(image_id: str, sha256: str, _repo, _storage, _actor) -> tuple[DicomImage, bool]:
    """(DICOM, sha256 일치 여부). 실패하면 예외를 내므로 오류 결과는 캐시되지 않는다."""
    stored = load_stored_image(_repo, _storage, _actor, image_id)
    try:
        return load_dicom(stored.data), stored.sha256_matches
    except DicomReadError as exc:
        raise ImageError(f"DICOM 파일을 읽을 수 없습니다. {exc}") from exc


@st.cache_data(show_spinner=False, ttl=_CACHE_SECONDS, max_entries=64)
def _cached_window(image_id: str, sha256: str, level: float, width: float, _dicom: DicomImage):
    return apply_window(_dicom.pixels, level, width, invert=_dicom.meta.is_monochrome1)


@st.cache_resource(show_spinner=False)
def _cached_model(weights: str):
    """AI 모델을 서버에서 한 번만 불러온다(모든 사용자가 같이 쓴다). 실패(예외)는 캐시되지 않는다."""
    return classifier.load_model(weights)


def _load_model():
    return _cached_model(classifier.WEIGHTS)


# ---------------------------------------------------------------- 화면


def render_viewer_page() -> None:
    actor = get_actor()
    if actor is None:
        st.title("상세·뷰어", anchor=False)
        st.warning("로그인 정보가 없습니다.")
        return
    case_id = st.session_state.get(SELECTED_CASE_KEY)
    if not case_id:
        st.title("상세·뷰어", anchor=False)
        st.info("케이스를 먼저 골라 주세요. 케이스 목록에서 행을 선택하면 이곳으로 이동합니다.")
        return

    repo = get_repo_or_stop()
    storage = get_storage_or_stop()
    try:
        case = get_visible_case(repo, actor, case_id)
        images = list_case_images(repo, actor, case_id)
    except (PermissionDenied, CaseError, ImageError) as err:
        st.title("상세·뷰어", anchor=False)
        st.error(err.message)
        return

    image_id = _render_header(repo, case, images)
    if image_id is None:
        st.info("이 케이스에는 아직 영상이 없습니다.")
        return
    image = next(i for i in images if i.image_id == image_id)
    image_no = next(n for n, i in enumerate(images, 1) if i.image_id == image_id)

    try:
        dicom, sha_ok = _cached_original(image.image_id, image.sha256, repo, storage, actor)
    except (ImageError, PermissionDenied) as err:
        st.error(err.message)
        return
    if not sha_ok:
        st.warning("원본 파일의 sha256이 저장된 값과 다릅니다. 업로드 후 파일이 바뀌었을 수 있습니다.")

    try:
        annotations = list_image_annotations(repo, actor, image.image_id)
    except (PermissionDenied, AnnotationEditError) as err:
        st.error(err.message)
        return
    try:
        measurements = list_image_measurements(repo, actor, image.image_id)
    except (PermissionDenied, MeasurementEditError) as err:
        st.error(err.message)
        return
    left, right = st.columns([5, 2], gap="medium")  # 오른쪽 카드가 너무 좁으면 글자가 한두 자씩 줄바꿈된다
    with right:  # AI 버튼을 누른 결과가 영상 모서리 글자에도 바로 나오도록 오른쪽을 먼저 그린다
        _render_image_info(repo, case, image, dicom)
        with st.container(border=True, key="card-ai"):
            _render_ai(repo, storage, actor, case, image)
        with st.container(border=True, key="card-measure"):
            _render_measure_list(repo, actor, case, image, measurements)
        with st.container(border=True, key="card-boxes"):
            _render_box_list(repo, actor, case, image, annotations)

    with left:
        if dicom.meta.pixel_spacing is None:
            st.warning(NO_SPACING_NOTICE)
        with st.container(key="viewer-toolbar"):
            row1 = st.container(horizontal=True, vertical_alignment="bottom", key="viewer-tools")
            row2 = st.container(horizontal=True, vertical_alignment="bottom", key="viewer-filters")
        with row1:
            mode_slot = st.container(width="content")
            view_slot = st.container(horizontal=True, width="content", vertical_alignment="bottom")
            action_slot = st.container(horizontal=True, width="content", vertical_alignment="bottom")
        stage = st.container(key="viewer-stage")
        status = st.container(key="viewer-status")
        inputs_slot = st.container()

        with view_slot:
            level, width, zoom, window = _view_popovers(image, dicom)
        try:
            gray = _cached_window(image.image_id, image.sha256, level, width, dicom)
        except WindowingError as err:
            st.error(str(err))
            return

        tool = _render_measure_tool(
            repo, storage, actor, case, image, dicom, annotations, mode_slot, action_slot, status, inputs_slot
        )
        with row2:
            view = _render_filter(repo, storage, actor, case, image, level, width, tool.roi, status)
            show_boxes = st.toggle("정답 박스 보이기", value=True, key=f"bshow-{image.image_id}")
        editing = st.session_state.get(f"bsel-{image.image_id}")
        shown_boxes = [
            Box(a.x, a.y, a.width, a.height) for a in annotations if show_boxes and a.annotation_id != editing
        ]  # 고치는 중인 박스는 노란색 대신 초록 미리보기로만 그린다

        overlays = [_to_overlay(m) for m in measurements] + tool.previews
        corners = _corner_lines(repo, actor, case, image, image_no, len(images), dicom, level, width, zoom, view)
        with stage:
            if view.compare and view.result is not None:
                _compare(gray, view.result, window, shown_boxes, view.run)
            else:
                shown = view.result if view.result is not None else gray
                _show_main(shown, window, shown_boxes, overlays, image, dicom, tool, corners)
        st.caption("노란 박스: 정답 표시 · 분홍색: 저장된 측정 · 초록색: 지금 그리는 측정·박스(저장 전)")

    with st.container(border=True, key="card-history"):
        st.markdown("##### 처리 이력")
        _render_history(repo, storage, actor, image, window)


def _render_header(repo, case, images) -> str | None:
    """케이스 제목·상태·검사 정보, 오른쪽에 영상 선택. 고른 영상 ID(영상이 없으면 None)를 돌려준다."""
    st.caption("케이스 목록 › 상세·뷰어")
    head, pick = st.columns([3, 1], vertical_alignment="bottom")
    color = _STATUS_COLORS.get(case.status, "gray")
    head.markdown(
        f"<h1 class='pacs-viewer-title'>케이스 <code>{case.case_id[:8]}…{case.case_id[-6:]}</code></h1>",
        unsafe_allow_html=True,
    )
    user = repo.get_user(case.assignee_uid) if case.assignee_uid else None
    assignee = user.email if user else "미배정"
    head.markdown(
        f":{color}-badge[{status_label(case.status)}] &nbsp; {exam_label(case.exam_type)} · 담당 {assignee.replace('@', chr(0x2060) + '@')}"
        f" · 등록 {case.created_at.astimezone(KST).strftime('%Y-%m-%d')}"
    )
    if not images:
        return None
    if len(images) == 1:
        return images[0].image_id
    labels = {img.image_id: f"{n}번째 영상 ({img.image_id[:8]})" for n, img in enumerate(images, 1)}
    with pick:
        return _pick_image(case.case_id, labels)


def _pick_image(case_id: str, labels: dict[str, str]) -> str:
    """영상 선택. 다른 화면에 다녀와도 고른 영상이 남도록 위젯 밖 키에도 저장한다.

    Streamlit은 화면에 그려지지 않은 위젯의 값을 지우므로, 다시 그릴 때 저장해 둔 값으로 되돌린다.
    """
    widget_key, saved_key = f"img-{case_id}", f"viewer-image-{case_id}"
    if widget_key not in st.session_state and st.session_state.get(saved_key) in labels:
        st.session_state[widget_key] = st.session_state[saved_key]
    image_id = st.selectbox("영상", list(labels), format_func=labels.get, key=widget_key)
    st.session_state[saved_key] = image_id
    return image_id


def _view_controls(image, dicom: DicomImage, zoom: float) -> ViewWindow:
    """확대했을 때 보이는 위치를 고르는 슬라이더(가운데 50%). 축소·원래 크기면 전체를 보여 준다."""
    cx = cy = 0.5
    if zoom > 1:
        p1, p2 = st.columns(2)
        cx = p1.slider("가로 위치 (왼쪽 → 오른쪽)", 0, 100, 50, step=5, format="%d%%", key=f"panx-{image.image_id}") / 100
        cy = p2.slider("세로 위치 (위 → 아래)", 0, 100, 50, step=5, format="%d%%", key=f"pany-{image.image_id}") / 100
    rows, cols = dicom.pixels.shape[:2]
    window = view_window(cols, rows, zoom, cx, cy)
    if zoom > 1:
        st.caption(
            f"확대 중: 원본 가로 {window.x0}–{window.x0 + window.width}, 세로 {window.y0}–{window.y0 + window.height} 영역을 보고 있습니다."
        )
    return window


def _show(
    gray, window: ViewWindow, boxes: list[Box] | None = None, rois: list[Box] | None = None,
    measures: list[MeasureOverlay] | None = None,
) -> None:
    """보이는 영역만 일정한 너비로 그린다(칸이 더 좁으면 Streamlit이 칸 너비에 맞춰 줄인다)."""
    rgb = render_view(gray, window, boxes, rois=rois, measures=measures)
    st.image(rgb, width=rgb.shape[1])


def _show_main(gray, window: ViewWindow, boxes, overlays, image, dicom, tool, corners: dict[str, list[str]]) -> None:
    """메인 영상. 네 모서리에 PACS식 정보 글자를 쓴다. 측정할 수 있는 사용자에게는 클릭을 받는 부품으로 그리고,
    그린 크기·보이는 영역을 기록해 다음 클릭을 원본 좌표로 바꿀 때 쓴다(클릭은 이번에 그린 영상 위에서 일어난다)."""
    rgb = draw_corner_text(render_view(gray, window, boxes, measures=overlays), corners)
    if tool.click_key is None or _click_image is None:
        st.image(rgb, width=rgb.shape[1])
        return
    st.session_state[_view_key(image.image_id)] = (window, rgb.shape[1], rgb.shape[0], dicom.meta.columns, dicom.meta.rows)
    # 클릭 부품은 처음 그릴 때의 높이를 계속 쓰므로, 창 크기를 바꾸면 영상 아래가 잘리거나 빈칸이 생긴다.
    # 틀의 높이를 영상 비율로 정해 너비가 바뀔 때마다 높이도 따라가게 한다(클릭 좌표는 부품이 보고한 크기로 바꾸므로 그대로 맞다).
    st.html(
        f"<style>.st-key-viewer-stage iframe {{ aspect-ratio: {rgb.shape[1]} / {rgb.shape[0]}; height: auto !important; }}</style>"
    )
    _click_image(
        rgb, key=tool.click_key, width="stretch", image_format="JPEG", jpeg_quality=90, cursor="crosshair",
        on_click=tool.on_click,
    )


def _reset_view(image_id: str) -> None:
    """밝기·대비, 확대, 보이는 위치를 처음 값으로(위젯이 그려지기 전에 실행되는 콜백)."""
    for prefix in ("level", "width", "zoom", "panx", "pany"):
        st.session_state.pop(f"{prefix}-{image_id}", None)


def _view_popovers(image, dicom: DicomImage):
    """도구 막대의 보기 조절: 밝기·대비(windowing), 확대·보이는 위치, 초기화. (level, width, zoom, window)."""
    iid = image.image_id
    d_level, d_width = default_window(dicom)
    lo, hi = float(dicom.pixels.min()), float(dicom.pixels.max())
    span = max(hi - lo, 1.0)
    wmax = max(span * 2, d_width * 2, 2.0)
    step = 1.0 if span > 20 else span / 255
    shown_l = st.session_state.get(f"level-{iid}", float(d_level))
    shown_w = st.session_state.get(f"width-{iid}", float(d_width))
    with st.popover(f"밝기·대비  W {shown_w:g} · L {shown_l:g}"):
        level = st.slider("중심값 (밝기)", lo - span, hi + span, float(d_level), step=step, key=f"level-{iid}")
        width = st.slider("폭 (대비)", step, wmax, float(d_width), step=step, key=f"width-{iid}")
        st.caption(f"DICOM 기본값: 중심 {d_level:g}, 폭 {d_width:g} · 영상 크기 {dicom.meta.columns}×{dicom.meta.rows}px")
    with st.popover(f"확대 {st.session_state.get(f'zoom-{iid}', 1.0):.2f}×"):
        zoom = st.slider("확대·축소", MIN_ZOOM, MAX_ZOOM, 1.0, step=0.25, key=f"zoom-{iid}")
        window = _view_controls(image, dicom, zoom)
    st.button("초기화", key=f"vreset-{iid}", on_click=_reset_view, args=(iid,), help="밝기·대비와 확대를 처음 값으로 되돌립니다.")
    return level, width, zoom, window


class _View:
    """보기 필터 결과: 영상 창에 보일 결과 영상(원본이면 None), 그 실행 기록, 나란히 비교 여부."""

    def __init__(self, result=None, run=None, compare: bool = False):
        self.result = result
        self.run = run
        self.compare = compare


def _mark_filter(image_id: str) -> None:
    """필터나 세부 설정을 바꾸면 다음 화면에서 한 번 실행한다(같은 조건이면 기존 결과를 쓴다)."""
    st.session_state[f"vpending-{image_id}"] = True


def _render_filter(repo, storage, actor, case, image, level, width, roi, status) -> _View:
    """도구 막대 둘째 줄: 보기 필터(원본/선명하게/잡음 줄이기/윤곽 나누기)와 세부 설정.

    필터를 고르면 그때의 밝기·대비로 처리를 실행해 결과를 영상 창에 보여 주고 처리 이력에 남긴다.
    밝기·대비를 움직일 때마다 다시 실행하지는 않는다(이력이 쌓이지 않게). 다시 적용은 상태 줄의 버튼으로 한다.
    """
    iid = image.image_id
    allowed = can(actor, RUN_EXECUTE, case)
    choice = st.radio(
        "보기 필터", FILTERS, format_func=FILTER_LABELS.get, horizontal=True, key=f"vfilter-{iid}",
        disabled=not allowed, on_change=_mark_filter, args=(iid,),
    )
    with st.popover("세부 설정", disabled=not allowed):
        st.caption("기본값으로도 충분합니다. 바꾸면 새 실행으로 기록됩니다.")
        kernel = st.number_input(
            "잡음 줄이기 · 커널 크기 (3 이상의 홀수)", min_value=3, value=3, step=2, key="p-k", on_change=_mark_filter, args=(iid,)
        )
        clip = st.number_input(
            "선명하게 · 대비 제한 (clip_limit)", min_value=0.1, value=2.0, step=0.5, key="p-c", on_change=_mark_filter, args=(iid,)
        )
        tiles = st.number_input(
            "선명하게 · 칸 수 (tile_grid_size)", min_value=1, value=8, step=1, key="p-t", on_change=_mark_filter, args=(iid,)
        )
        use_roi = st.checkbox(
            "넓이·ROI 사각형을 함께 기록 (결과 영상의 ROI 통계를 특징값에 넣기)", value=True, key=f"useroi-{iid}",
            disabled=roi is None, on_change=_mark_filter, args=(iid,),
        )
        st.caption(f"현재 밝기·대비(중심 {level:g}, 폭 {width:g})를 적용한 8비트 영상에 처리하며, 이 값도 기록됩니다.")

    # 원본과 처리 결과 비교(안내문 이미지 뷰어 필수 기준)는 바로 보이도록 도구 막대에 둔다
    compare = st.toggle("원본과 나란히 비교", key=f"vcompare-{iid}", disabled=not allowed or choice == ORIGINAL)
    run_key, pending_key = f"vrun-{iid}", f"vpending-{iid}"
    if not allowed:
        with status:
            st.caption("보기 필터는 관리자와 담당 검토자만 쓸 수 있습니다. 이전 결과는 처리 이력 탭에서 볼 수 있습니다.")
    if choice == ORIGINAL or not allowed:
        st.session_state.pop(run_key, None)
        st.session_state.pop(pending_key, None)
        return _View()

    if st.session_state.pop(pending_key, False) or run_key not in st.session_state:
        params = {MEDIAN: {"kernel_size": int(kernel)}, CLAHE: {"clip_limit": float(clip), "tile_grid_size": int(tiles)}}.get(choice, {})
        region = (roi["x"], roi["y"], roi["width"], roi["height"]) if use_roi and roi else None
        try:
            with st.spinner("필터를 적용하는 중입니다..."):
                outcome = run_processing(
                    repo, storage, actor, image_id=iid, algorithm=choice, params=params, level=level, width=width, roi=region,
                )
        except (ProcessingError, PermissionDenied) as err:
            st.session_state.pop(run_key, None)
            with status:
                st.error(err.message)
            return _View()
        st.session_state[run_key] = outcome.run.run_id
        st.toast("같은 조건의 기존 결과를 불러왔습니다." if outcome.reused else "필터를 적용하고 처리 이력에 저장했습니다.")

    try:
        run, result = load_run_result(repo, storage, actor, st.session_state[run_key])
    except (ProcessingError, PermissionDenied) as err:
        st.session_state.pop(run_key, None)
        with status:
            st.error(err.message)
        return _View()
    used = run.params.get("window") or {}
    with status:
        if used and (used.get("level"), used.get("width")) != (level, width):
            st.caption(
                f"필터 결과는 적용할 때의 밝기·대비(중심 {used['level']:g}, 폭 {used['width']:g}) 기준입니다. "
                "지금 값으로 보려면 다시 적용하세요."
            )
            st.button("지금 밝기·대비로 다시 적용", key=f"vreapply-{iid}", on_click=_mark_filter, args=(iid,))
        else:
            st.caption(f"보기 필터: {FILTER_LABELS[choice]} · 처리 이력에 기록되었습니다.")
        if compare:
            st.caption("비교 보기에서는 영상을 클릭해 측정할 수 없습니다. 측정하려면 비교 보기를 끄세요.")
    return _View(result, run, compare)


def _corner_lines(repo, actor, case, image, n: int, total: int, dicom, level, width, zoom, view: _View) -> dict:
    """영상 네 모서리 글자(영어, ASCII). 환자 ID는 화면에 보이지 않는다(DicomMeta.patient_id 규칙)."""
    m = dicom.meta
    exam = " ".join(x for x in (m.modality, m.body_part, m.view_position) if x) or "-"
    spacing = m.pixel_spacing
    ai = ""
    try:
        run = latest_ai_run(repo, actor, image.image_id)
    except (AIInferenceError, PermissionDenied):
        run = None
    if run is not None:
        v = describe_ai_run(run)
        ai = f"AI: {v.judgment or '-'}" + ("" if v.score is None else f" {v.score:.2f}")
    flt = FILTER_CORNER.get(view.run.algorithm, view.run.algorithm) if view.run is not None else FILTER_CORNER[ORIGINAL]
    return {
        "tl": [f"Case {case.case_id[:8]}", exam, f"Image {n} / {total}"],
        "tr": [f"W {width:g}  L {level:g}", f"Filter: {flt}"],
        "bl": [f"Zoom {zoom:.2f}x", f"{m.columns} x {m.rows} px"],
        "br": [f"Spacing {spacing[1]:.3f} mm" if spacing else "Spacing: none (px)", ai],
    }


def _render_image_info(repo, case, image, dicom) -> None:
    """오른쪽 맨 위 카드: DICOM에서 읽은 영상 정보. 검사 구분과 DICOM 촬영 방향이 다르면 알려 준다."""
    m = dicom.meta
    spacing = m.pixel_spacing
    rows = [
        ("모달리티", f"{m.modality or '-'} · {m.body_part or '-'}"),
        ("촬영 방향", m.view_position or "-"),
        ("영상 크기", f"{m.columns} × {m.rows} px"),
        ("PixelSpacing", "없음 (픽셀 단위로 측정)" if spacing is None else f"{spacing[0]:g} × {spacing[1]:g} mm"),
        ("영상 ID", image.image_id[:8] + "…"),
    ]
    with st.container(border=True, key="card-info"):
        st.markdown("##### 영상 정보")
        st.markdown(
            "".join(f"<div class='pacs-kv'><span>{k}</span><span>{v}</span></div>" for k, v in rows),
            unsafe_allow_html=True,
        )
        _render_image_checks(repo, case, image, dicom)


def _render_image_checks(repo, case, image, dicom) -> None:
    """등록 영상 자동 점검 결과(특화 기능 2). 점검 기능 전에 올린 영상은 지금 계산해서 보여 준다."""
    try:
        codes, others = image_checks(repo, image, dicom.meta, case.exam_type)
    except Exception:  # 보조 정보라 실패해도 뷰어는 연다
        st.caption("자동 점검 결과를 읽지 못했습니다.")
        return
    if not codes:
        st.markdown(":green-badge[자동 점검 통과]")
    else:
        st.markdown(f":orange-badge[자동 점검: 확인 필요 {len(codes)}]")
        for code in codes:
            text = describe(code, dicom.meta, case.exam_type)
            if code == DUPLICATE and others:
                text += " 같은 파일: " + ", ".join(f"케이스 {o.case_id[:8]}…" for o in others)
            st.caption(text)
    if image.check_codes is None:
        st.caption("점검 기능 전에 올린 영상이라 지금 계산한 결과입니다(저장은 관리자 점검 때).")


def _box_name(n: int, a) -> str:
    return f"{n}. {a.label} ({a.x:g}, {a.y:g}, {a.width:g}×{a.height:g})"


def _start_box_edit(image_id: str, ann) -> None:
    """목록에서 '다시 그리기': 박스 모드로 바꾸고 그 박스의 좌표를 미리 채운다(위젯이 그려지기 전 콜백)."""
    st.session_state[f"mkind-{image_id}"] = KIND_BOX
    st.session_state[f"bsel-{image_id}"] = ann.annotation_id
    st.session_state[f"blabel-{image_id}"] = ann.label
    st.session_state.pop(f"mfirst-{image_id}-{KIND_BOX}", None)
    for name, key in _input_keys(image_id, KIND_BOX).items():
        st.session_state[key] = float(getattr(ann, name))


def _start_new_box(image_id: str) -> None:
    st.session_state[f"mkind-{image_id}"] = KIND_BOX
    st.session_state.pop(f"bsel-{image_id}", None)
    _clear_measure(image_id, KIND_BOX)


def _cancel_box_edit(image_id: str) -> None:
    st.session_state.pop(f"bsel-{image_id}", None)
    _clear_measure(image_id, KIND_BOX)


def _render_box_list(repo, actor, case, image, annotations) -> None:
    """오른쪽 정답 박스 카드: 목록, 그리고 권한이 있으면 새로 그리기·다시 그리기·삭제."""
    iid = image.image_id
    st.markdown(f"##### 정답 박스 {len(annotations) or ''}".rstrip())
    st.caption("데이터의 정답 표시입니다. AI가 찾은 결과가 아닙니다.")
    if annotations:
        emails: dict = {}
        st.dataframe(
            [
                {
                    "#": n, "라벨": a.label, "위치·크기 (px)": f"({a.x:g}, {a.y:g}) {a.width:g}×{a.height:g}",
                    "작성자": _author_email(repo, emails, a.author_uid),
                    "수정": a.updated_at.astimezone(KST).strftime("%m-%d %H:%M"),
                }
                for n, a in enumerate(annotations, 1)
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("이 영상에는 박스가 없습니다.")
    if not can(actor, ANNOTATION_EDIT, case):
        return
    st.button("새 박스 그리기", key=f"bnew-{iid}", on_click=_start_new_box, args=(iid,), width="stretch")
    if not annotations:
        return
    names = {a.annotation_id: _box_name(n, a) for n, a in enumerate(annotations, 1)}
    pick = st.selectbox("고를 박스", list(names), format_func=names.get, key=f"bpick-{iid}")
    chosen = next(a for a in annotations if a.annotation_id == pick)
    c1, c2 = st.columns(2)
    c1.button("다시 그리기", key=f"bedit-{iid}", on_click=_start_box_edit, args=(iid, chosen), width="stretch")
    if c2.button("박스 삭제", key=f"bdel-{iid}", width="stretch"):
        try:
            delete_box(repo, actor, pick)
        except (AnnotationEditError, PermissionDenied) as err:
            st.error(err.message)
            return
        if st.session_state.get(f"bsel-{iid}") == pick:
            _cancel_box_edit(iid)
        st.session_state.pop(f"bpick-{iid}", None)
        st.toast("박스를 삭제했습니다.")
        st.rerun()


# ---------------------------------------------------------------- 측정


class _Tool:
    """측정 도구가 영상 그리기에 넘기는 것: 미리보기, ROI, 클릭 부품 키와 콜백(측정할 수 없으면 None)."""

    def __init__(self, previews=None, roi=None, click_key=None, on_click=None):
        self.previews: list[MeasureOverlay] = previews or []
        self.roi: dict | None = roi
        self.click_key: str | None = click_key
        self.on_click = on_click


def _view_key(image_id: str) -> str:
    return f"mview-{image_id}"


def _input_keys(image_id: str, kind: str) -> dict[str, str]:
    """좌표 입력칸의 키 (좌표 이름 → 위젯 키). 클릭하면 이 키에 값을 넣는다."""
    k = f"{image_id}-{kind}"
    if kind == KIND_DISTANCE:
        return {"x1": f"mx1-{k}", "y1": f"my1-{k}", "x2": f"mx2-{k}", "y2": f"my2-{k}"}
    return {"x": f"mx-{k}", "y": f"my-{k}", "width": f"mw-{k}", "height": f"mh-{k}"}


def _clear_measure(image_id: str, kind: str) -> None:
    """찍던 측정을 비운다(입력칸이 그려지기 전이나 콜백에서만 부른다)."""
    for key in _input_keys(image_id, kind).values():
        st.session_state[key] = None
    st.session_state.pop(f"mfirst-{image_id}-{kind}", None)


def _on_measure_click(image_id: str, kind: str) -> None:
    """영상 클릭 콜백(화면을 다시 그리기 전에 실행된다): 클릭 위치를 원본 좌표로 바꿔 점을 쌓는다."""
    view = st.session_state.get(_view_key(image_id))
    value = st.session_state.get(f"mclick-{image_id}-{kind}")
    if not view:
        return
    window, shown_w, shown_h, cols, rows = view
    point = click_to_original(value, window, shown_w, shown_h, cols, rows)
    if point is None:
        return
    first_key = f"mfirst-{image_id}-{kind}"
    first, coords = measure_click(kind, st.session_state.get(first_key), point)
    if coords is None:  # 새 측정을 시작한다: 이전 좌표는 비운다
        _clear_measure(image_id, kind)
        st.session_state[first_key] = first
        return
    st.session_state.pop(first_key, None)
    for name, key in _input_keys(image_id, kind).items():
        st.session_state[key] = float(coords[name])


def _overlay_text(kind: str, value: float, unit: str, width, height) -> str:
    """영상 위에 쓸 글자. 그리기 글꼴이 ×, ², ³을 못 그려서 ASCII로 바꾼다."""
    return format_measurement(kind, value, unit, width, height).replace("×", "x").replace("²", "2")


def _to_overlay(m) -> MeasureOverlay:
    """저장된 측정을 그대로 그린다(값은 저장값, 다시 계산하지 않는다)."""
    return MeasureOverlay(m.kind, m.coords, _overlay_text(m.kind, m.value, m.unit, m.width, m.height))


def _author_email(repo, cache: dict, uid: str) -> str:
    if uid not in cache:
        user = repo.get_user(uid)
        cache[uid] = user.email if user else uid
    return cache[uid]


def _spacing_text(m) -> str:
    return "없음" if m.pixel_spacing is None else f"{m.pixel_spacing[0]:g} × {m.pixel_spacing[1]:g} mm"


def _render_measure_list(repo, actor, case, image, measurements) -> None:
    """영상 옆 측정 목록: 종류, 값, 작성자, 시간. 권한이 있으면 삭제할 수 있다."""
    st.markdown("##### 측정")
    if not measurements:
        st.caption("이 영상에는 측정이 없습니다.")
        return
    emails: dict = {}
    st.dataframe(
        [
            {
                "종류": MEASURE_KIND_LABELS[m.kind],
                "값": format_measurement(m.kind, m.value, m.unit, m.width, m.height),
                "작성자": _author_email(repo, emails, m.author_uid),
                "시간": m.created_at.astimezone(KST).strftime("%m-%d %H:%M"),
            }
            for m in measurements
        ],
        hide_index=True,
        use_container_width=True,
    )
    if not can(actor, ANNOTATION_EDIT, case):
        return
    names = {
        m.measurement_id: f"{n}. {MEASURE_KIND_LABELS[m.kind]} {format_measurement(m.kind, m.value, m.unit, m.width, m.height)}"
        for n, m in enumerate(measurements, 1)
    }
    pick = st.selectbox("삭제할 측정", list(names), format_func=names.get, key=f"mdel-sel-{image.image_id}")
    if st.button("측정 삭제", key=f"mdel-{image.image_id}"):
        try:
            delete_image_measurement(repo, actor, image.image_id, pick)
        except (MeasurementEditError, PermissionDenied) as err:
            st.error(err.message)
            return
        st.toast("측정을 삭제했습니다.")
        st.rerun()


def _render_measure_tool(
    repo, storage, actor, case, image, dicom, annotations, mode_slot, action_slot, bar, inputs_slot
) -> _Tool:
    """영상 위 그리기 도구: 모드(거리 / 넓이·ROI / 박스) → 영상을 두 번 클릭 → 미리보기 → 저장.

    거리·넓이는 측정으로, 박스는 정답 박스로 저장한다(오른쪽 목록에서 고른 박스를 고치는 중이면 그 박스를 고친다).
    mode_slot·action_slot(도구 막대): 모드, 라벨, 다시 찍기·저장 버튼. bar(영상 아래 상태 줄): 안내, 미리보기 값, ROI 통계.
    inputs_slot: 좌표 직접 입력(접힘).
    """
    spacing = dicom.meta.pixel_spacing
    if not can(actor, ANNOTATION_EDIT, case):
        with bar:
            st.info("측정과 박스는 관리자와 담당 검토자만 그리고 고칠 수 있습니다. 저장된 것은 영상과 오른쪽 목록에서 볼 수 있습니다.")
        return _Tool()

    cols, rows = dicom.meta.columns, dicom.meta.rows
    c_reset, c_save = action_slot, action_slot
    kind = mode_slot.radio(
        "도구", [KIND_DISTANCE, KIND_AREA, KIND_BOX], format_func=TOOL_LABELS.get, horizontal=True,
        key=f"mkind-{image.image_id}",
    )
    editing = st.session_state.get(f"bsel-{image.image_id}") if kind == KIND_BOX else None
    editing_no = next((n for n, a in enumerate(annotations, 1) if a.annotation_id == editing), None)
    if editing and editing_no is None:  # 고치던 박스가 지워졌다
        st.session_state.pop(f"bsel-{image.image_id}", None)
        editing = None
    label = None
    if kind == KIND_BOX:
        options = BOX_LABELS + [x for x in [st.session_state.get(f"blabel-{image.image_id}")] if x and x not in BOX_LABELS]
        label = action_slot.selectbox("라벨", options, key=f"blabel-{image.image_id}")
    k = f"{image.image_id}-{kind}"
    keys = _input_keys(image.image_id, kind)
    if st.session_state.pop(f"mreset-{k}", False):  # 저장한 직후: 입력칸이 그려지기 전에 비운다
        _clear_measure(image.image_id, kind)
    if st.session_state.pop(f"bdone-{image.image_id}", False):
        st.session_state.pop(f"bsel-{image.image_id}", None)
        editing = editing_no = None
    for key in keys.values():
        st.session_state.setdefault(key, None)

    # 좌표 직접 입력(접힘): 클릭한 값이 여기 들어가고, 숫자로 고칠 수도 있다
    with inputs_slot.expander("좌표 직접 입력·수정 (원본 픽셀, 왼쪽 위가 원점)"):
        st.caption(f"가로 0–{cols}, 세로 0–{rows}. 영상을 클릭하면 자동으로 채워집니다.")
        c = st.columns(4)
        names = ["점 1 x", "점 1 y", "점 2 x", "점 2 y"] if kind == KIND_DISTANCE else ["x", "y", "width", "height"]
        limits = [cols, rows, cols, rows]
        values = {
            name: c[i].number_input(label, min_value=0.0, max_value=float(limits[i]), step=1.0, key=key)
            for i, ((name, key), label) in enumerate(zip(keys.items(), names))
        }

    first = st.session_state.get(f"mfirst-{k}")
    previews: list[MeasureOverlay] = []
    if first is not None:  # 첫 점만 찍은 상태: 점 하나를 보여 준다
        previews.append(MeasureOverlay(KIND_DISTANCE, {"x1": first[0], "y1": first[1], "x2": first[0], "y2": first[1]}, "", pending=True))

    msg_slot, stats_slot = bar.container(), bar.container()  # 상태 줄: 안내·미리보기 → ROI 통계 순서
    coords = values if all(v is not None for v in values.values()) else None
    text = shown = ""
    roi = None
    if coords is not None:
        try:
            if kind == KIND_BOX:
                if coords["width"] <= 0 or coords["height"] <= 0:
                    raise ValueError("박스의 폭과 높이는 0보다 커야 합니다.")
                text = label or ""
                shown = f"{label} ({coords['x']:g}, {coords['y']:g}) {coords['width']:g}×{coords['height']:g} px"
            elif kind == KIND_DISTANCE:
                r = measure_distance((coords["x1"], coords["y1"]), (coords["x2"], coords["y2"]), spacing, cols, rows)
                text, shown = _overlay_text(kind, r.value, r.unit, None, None), format_measurement(kind, r.value, r.unit)
            else:
                box = Box(coords["x"], coords["y"], coords["width"], coords["height"])
                r = measure_area(box, spacing, cols, rows)
                text = _overlay_text(kind, r.value, r.unit, r.width, r.height)
                shown = format_measurement(kind, r.value, r.unit, r.width, r.height)
                roi = _render_roi_stats(stats_slot, inputs_slot, dicom, box)
        except (MeasureError, ValueError) as err:
            with msg_slot:
                st.caption(f"미리보기 없음: {err}")
            coords = None
    if coords is not None:  # 박스도 넓이처럼 점선 사각형으로 미리 보여 준다
        previews.append(MeasureOverlay(KIND_AREA if kind == KIND_BOX else kind, coords, text, pending=True))

    clickable = _click_image is not None
    with msg_slot:
        if editing:
            st.caption(f"{editing_no}번 박스를 고치는 중입니다. 새 위치의 두 모서리를 클릭한 뒤 '박스 저장'을 누르세요.")
            st.button("고치기 취소", key=f"bcancel-{image.image_id}", on_click=_cancel_box_edit, args=(image.image_id,))
        if first is not None:
            st.caption(f"첫 점 ({first[0]:g}, {first[1]:g})을 찍었습니다. 두 번째 점을 클릭하세요.")
        elif coords is not None and kind == KIND_BOX:
            st.caption(f"미리보기(초록색): {shown}. 다시 클릭하면 새로 그립니다.")
        elif coords is not None:
            st.caption(f"미리보기(초록색): {shown}. 저장하면 서버가 다시 계산해 기록합니다. 다시 클릭하면 새로 찍습니다.")
        elif clickable:
            how = "시작점과 끝점" if kind == KIND_DISTANCE else "사각형의 두 모서리(대각선 양 끝)"
            st.caption(f"영상 위에서 {how}을 차례로 클릭하세요.")
        else:
            st.caption("클릭 측정 부품이 설치되지 않았습니다(pip install -r requirements.txt). 아래 칸에 좌표를 입력해 측정할 수 있습니다.")
    c_reset.button(
        "다시 찍기", key=f"mclear-{k}", on_click=_clear_measure, args=(image.image_id, kind),
        disabled=first is None and coords is None,
    )
    save_label = "박스 저장" if kind == KIND_BOX else "측정 저장"
    if c_save.button(save_label, type="primary", key=f"msave-{k}", disabled=coords is None):
        try:
            if kind == KIND_BOX and editing:
                update_box(repo, storage, actor, editing, label=label, **coords)
            elif kind == KIND_BOX:
                add_box(repo, storage, actor, image_id=image.image_id, label=label, **coords)
            elif kind == KIND_DISTANCE:
                add_distance(repo, storage, actor, image_id=image.image_id, **coords)
            else:
                add_area(repo, storage, actor, image_id=image.image_id, **coords)
        except (MeasurementEditError, AnnotationEditError, PermissionDenied) as err:
            with bar:
                st.error(err.message)
        else:
            st.session_state[f"mreset-{k}"] = True
            if kind == KIND_BOX:
                st.session_state[f"bdone-{image.image_id}"] = True  # 다음 화면에서 고치기 상태를 끝낸다
            st.toast("박스를 저장했습니다." if kind == KIND_BOX else "측정을 저장했습니다.")
            st.rerun()

    if roi is None:
        st.session_state.pop(f"roi-{image.image_id}", None)
    else:
        st.session_state[f"roi-{image.image_id}"] = roi
    return _Tool(
        previews, roi,
        click_key=f"mclick-{k}" if clickable else None,
        on_click=partial(_on_measure_click, image.image_id, kind),
    )


def _render_roi_stats(slot, detail_slot, dicom, box: Box) -> dict | None:
    """넓이·ROI 사각형 안의 원본 픽셀 통계(windowing 적용 전). 사각형이 걸친 픽셀을 모두 포함한다."""
    roi = roi_from_rect(box, dicom.meta.columns, dicom.meta.rows)
    if roi is None:
        return None
    try:
        stats = roi_stats(dicom.pixels, roi["x"], roi["y"], roi["width"], roi["height"])
    except RoiError as err:
        with slot:
            st.caption(f"ROI 통계를 계산할 수 없습니다. {err}")
        return None
    with slot:
        st.markdown(
            f"**ROI 통계** (원본 픽셀 값) · 평균 `{stats.mean:.1f}` · 표준편차 `{stats.std:.1f}` · "
            f"최소 `{stats.min:g}` · 최대 `{stats.max:g}` · 픽셀 수 `{stats.area:,}`"
        )
    with detail_slot.expander("ROI를 처리 이력에 넣는 형태 (roi, features)"):
        st.json({"roi": roi, "features": stats_to_dict(stats)})
    return roi


# ---------------------------------------------------------------- 영상 처리


def _compare(original, result, window: ViewWindow, boxes, run) -> None:
    a, b = st.columns(2)
    with a:
        st.markdown("**원본 (windowing 적용)**")
        _show(original, window, boxes)
    with b:
        st.markdown(f"**결과 · {ALGORITHM_LABELS.get(run.algorithm, run.algorithm)}**")
        _show(result, window)
    with st.expander("실행 조건과 특징값 (params, roi, features)"):
        st.json({"params": run.params, "roi": run.roi, "features": run.features, "version": run.version})


# ---------------------------------------------------------------- AI 추론

_JUDGMENT_COLORS = {"suspect": "red", "normal": "green", "hold": "orange"}


def _render_ai(repo, storage, actor, case, image) -> None:
    st.markdown("##### AI 참고 의견")
    st.caption(AI_DISCLAIMER)
    st.caption("AI 결과는 모델이 추정한 값입니다. 영상의 노란 박스(데이터에 붙은 정답)와는 서로 다른 것입니다.")
    shown_key = f"ai-shown-{image.image_id}"

    if can(actor, AI_INFER, case):
        # 판정 기준(의심 ≥ 0.55, 정상 < 0.25)은 성능 평가로 정한 고정값이다(README "AI 모델"). 사용자는 바꾸지 않는다.
        if st.button("AI 추론", key=f"ai-run-{image.image_id}", type="primary", use_container_width=True):
            try:
                with st.spinner("AI 추론 중입니다... 처음 실행은 모델을 불러오느라 시간이 더 걸립니다."):
                    outcome = run_ai_inference(repo, storage, actor, image_id=image.image_id, load_model=_load_model)
            except AIInferenceError as err:
                st.error(err.message)
                if err.reason in (NO_PACKAGE, NO_WEIGHTS):
                    st.caption("서버에 AI 모델이 준비되지 않았습니다. README의 'AI 모델 설치 (선택)'를 확인해 주세요.")
            except PermissionDenied as err:
                st.error(err.message)
            else:
                st.session_state[shown_key] = outcome.run.run_id
                st.success("같은 조건의 기존 결과를 불러왔습니다." if outcome.reused else "추론을 마치고 이력에 저장했습니다.")
    else:
        st.caption("AI 추론은 관리자와 담당 검토자만 실행할 수 있습니다. 이전 결과는 볼 수 있습니다.")

    # 이번 접속에서 고른 결과 → 없으면 이 영상의 가장 최근 AI 기록
    try:
        run = get_ai_run(repo, actor, st.session_state[shown_key]) if shown_key in st.session_state else None
        if run is None or run.image_id != image.image_id:
            run = latest_ai_run(repo, actor, image.image_id)
    except (AIInferenceError, PermissionDenied) as err:
        st.error(err.message)
        return
    if run is None:
        st.caption("아직 AI 추론 기록이 없습니다.")
        return
    _show_ai_result(run)


def _show_ai_result(run) -> None:
    view = describe_ai_run(run)
    st.metric("폐렴 의심 점수", "-" if view.score is None else f"{view.score:.3f}")
    color = _JUDGMENT_COLORS.get(view.judgment, "gray")
    st.markdown(f"판정: **:{color}[{view.judgment_label}]**")
    st.caption(f"모델: {view.model} · 가중치 {view.weights}")
    st.caption(f"판정 기준: 점수 {view.suspect_threshold} 이상 의심 · {view.normal_threshold} 미만 정상 · 그 사이 보류")
    if view.input_scaling == classifier.MINMAX:
        st.caption("주의: 이 영상은 밝기 범위를 영상별로 맞춰 계산했습니다. 다른 영상과 점수를 비교할 때 주의해 주세요.")
    when = run.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")
    took = "" if view.inference_seconds is None else f" · 추론 {view.inference_seconds:.2f}초"
    if view.model_load_seconds and view.model_load_seconds >= 0.5:  # 서버에서 처음 불러올 때만 보인다
        took += f" · 모델 불러오기 {view.model_load_seconds:.1f}초"
    st.caption(f"기록 시간: {when}{took}")


def _ai_summary(run) -> str:
    view = describe_ai_run(run)
    score = "-" if view.score is None else f"{view.score:.3f}"
    return f"점수 {score} · {view.judgment_label}"


# ---------------------------------------------------------------- 이력


def _render_history(repo, storage, actor, image, window: ViewWindow) -> None:
    try:
        runs = list_image_runs(repo, actor, image.image_id)
    except (ProcessingError, PermissionDenied) as err:
        st.error(err.message)
        return
    if not runs:
        st.caption("아직 실행 이력이 없습니다.")
        return
    emails = run_actor_emails(repo, runs)
    rows = [
        {
            "종류": KIND_LABELS.get(r.kind, r.kind),
            "알고리즘": ALGORITHM_LABELS.get(r.algorithm, r.algorithm),
            "버전": r.version,
            "AI 결과": _ai_summary(r) if r.kind == RUN_KIND_AI else "-",
            "실행 시간": r.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
            "실행자": emails.get(r.actor_uid, r.actor_uid),
        }
        for r in runs
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    ids = [r.run_id for r in runs]
    pick = st.selectbox(
        "다시 볼 실행", ids, format_func=lambda i: f"{rows[ids.index(i)]['실행 시간']} · {rows[ids.index(i)]['종류']} · {rows[ids.index(i)]['알고리즘']}",
        key=f"hist-{image.image_id}",
    )
    run = next(r for r in runs if r.run_id == pick)
    if run.kind == RUN_KIND_AI:
        st.markdown(f"**{KIND_LABELS[RUN_KIND_AI]}** · {run.algorithm} · 가중치 {run.version}")
        _show_ai_result(run)
        st.json({"params": run.params, "features": run.features})
        return
    st.markdown(f"**{KIND_LABELS.get(run.kind, run.kind)}** · {ALGORITHM_LABELS.get(run.algorithm, run.algorithm)} v{run.version}")
    if run.kind != RUN_KIND_IMAGE:
        st.json({"params": run.params, "features": run.features})
        return
    try:
        _, result = load_run_result(repo, storage, actor, run.run_id)
    except (ProcessingError, PermissionDenied) as err:
        st.error(err.message)
        return
    _show(result, window)
    st.json({"params": run.params, "roi": run.roi, "features": run.features})
