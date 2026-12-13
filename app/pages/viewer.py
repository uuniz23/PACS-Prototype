"""상세·뷰어 화면: 영상 보기(windowing, 확대·축소) → 측정·ROI(영상 클릭) → 박스 편집 → 처리 실행 → 이력 다시 보기.

- 케이스는 `st.session_state["selected_case_id"]`(케이스 목록에서 고른 것)를 쓴다.
- 박스는 데이터의 정답 표시이며 AI 결과가 아니다. AI 추론 결과(모델의 추정)는 오른쪽의 별도 영역에 나온다.
- AI 모델은 st.cache_resource로 서버에서 한 번만 불러온다. 불러오기에 실패하면 캐시되지 않아 설치 후 다시 시도할 수 있다.
- 측정(거리·넓이·ROI): 영상 위 도구 줄에서 모드를 고르고 영상을 두 번 클릭한다(거리는 시작점→끝점,
  넓이는 사각형의 두 모서리). 넓이 모드의 사각형은 ROI이기도 해서 평균·표준편차·최소·최대를 바로 보여 주고,
  영상 처리 실행 때 영역으로 넘길 수 있다. 클릭은 streamlit-image-coordinates 부품으로 받고, 확대·이동·칸 너비를
  반영해 원본 픽셀 좌표로 바꾼다(`core.viewer.click_to_original`). 좌표를 숫자로 고치는 칸도 접어서 남겨 둔다.
  저장값(좌표·값·단위)을 그대로 보여 주고 다시 계산하지 않는다.
  영상 위에는 분홍색(거리는 선, 넓이는 점선 사각형)으로 겹쳐 그린다. 정답 박스(노란 실선)와 섞이지 않는다.
- 박스 그리기 방식: 좌표 입력칸. (streamlit-drawable-canvas는 설치는 되지만 최신 Streamlit의 배경 영상 API와
  맞지 않는 것으로 알려져 있고, Windows·JCloud 설치 부담이 있어 쓰지 않는다.)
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
from app.services.cases import CaseError, get_visible_case
from app.services.firebase_client import get_repo_or_stop
from app.services.images import ImageError, list_case_images, load_stored_image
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
from app.services.repo import RUN_KIND_AI, RUN_KIND_IMAGE

try:  # 클릭 측정 부품. 아직 설치하지 않은 PC에서도 화면은 열리고, 좌표 입력으로 측정할 수 있다.
    from streamlit_image_coordinates import streamlit_image_coordinates as _click_image
except ImportError:  # pragma: no cover - 설치 여부에 따라 다르다
    _click_image = None

SELECTED_CASE_KEY = "selected_case_id"
TOOL_LABELS = {KIND_DISTANCE: "거리", KIND_AREA: "넓이·ROI"}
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
    st.title("상세·뷰어", anchor=False)
    st.caption("영상을 보고, 박스를 고치고, 처리를 실행해 결과를 원본과 비교합니다.")

    actor = get_actor()
    if actor is None:
        st.warning("로그인 정보가 없습니다.")
        return
    case_id = st.session_state.get(SELECTED_CASE_KEY)
    if not case_id:
        st.info("케이스를 먼저 골라 주세요. 케이스 목록에서 행을 선택하면 이곳으로 이동합니다.")
        return

    repo = get_repo_or_stop()
    storage = get_storage_or_stop()
    try:
        case = get_visible_case(repo, actor, case_id)
        images = list_case_images(repo, actor, case_id)
    except (PermissionDenied, CaseError, ImageError) as err:
        st.error(err.message)
        return

    st.subheader(f"케이스 {case.case_id}")
    if not images:
        st.info("이 케이스에는 아직 영상이 없습니다.")
        return

    labels = {img.image_id: f"{n}번째 영상 ({img.image_id[:8]})" for n, img in enumerate(images, 1)}
    image_id = _pick_image(case.case_id, labels) if len(images) > 1 else images[0].image_id
    image = next(i for i in images if i.image_id == image_id)

    try:
        dicom, sha_ok = _cached_original(image.image_id, image.sha256, repo, storage, actor)
    except (ImageError, PermissionDenied) as err:
        st.error(err.message)
        return
    if not sha_ok:
        st.warning("원본 파일의 sha256이 저장된 값과 다릅니다. 업로드 후 파일이 바뀌었을 수 있습니다.")

    # ---- windowing, 확대·축소 (영상 ID를 위젯 키에 넣어 영상이 바뀌면 처음 값으로 돌아간다)
    d_level, d_width = default_window(dicom)
    lo, hi = float(dicom.pixels.min()), float(dicom.pixels.max())
    span = max(hi - lo, 1.0)
    wmax = max(span * 2, d_width * 2, 2.0)
    step = 1.0 if span > 20 else span / 255
    c1, c2, c3 = st.columns(3)
    level = c1.slider("중심값 (밝기)", lo - span, hi + span, float(d_level), step=step, key=f"level-{image.image_id}")
    width = c2.slider("폭 (대비)", step, wmax, float(d_width), step=step, key=f"width-{image.image_id}")
    zoom = c3.slider("확대·축소", MIN_ZOOM, MAX_ZOOM, 1.0, step=0.25, key=f"zoom-{image.image_id}")
    st.caption(f"DICOM 기본값: 중심 {d_level:g}, 폭 {d_width:g} · 영상 크기 {dicom.meta.columns}×{dicom.meta.rows}px")
    window = _view_controls(image, dicom, zoom)

    try:
        gray = _cached_window(image.image_id, image.sha256, level, width, dicom)
    except WindowingError as err:
        st.error(str(err))
        return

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
    boxes = [Box(a.x, a.y, a.width, a.height) for a in annotations]

    left, right = st.columns([2, 1])  # 오른쪽(AI·박스·측정) 칸이 너무 좁으면 글자가 한두 자씩 줄바꿈된다
    with right:
        _render_ai(repo, storage, actor, case, image)
        st.markdown("#### 박스 (정답 표시)")
        st.caption("데이터에 붙은 정답 박스입니다. AI가 찾은 결과가 아닙니다.")
        if annotations:
            st.dataframe(
                [{"x": a.x, "y": a.y, "width": a.width, "height": a.height, "label": a.label} for a in annotations],
                hide_index=True,
                use_container_width=True,
            )
        else:
            st.caption("이 영상에는 박스가 없습니다.")
        _render_measure_list(repo, actor, case, image, measurements)

    with left:
        st.markdown("#### 원본 영상")
        # 놓이는 순서: 도구 줄 → 영상 → 범례·ROI 통계 → 좌표 직접 입력. 채우는 순서는 도구 → 영상이다.
        bar, image_slot, stats_slot, inputs_slot = st.container(), st.container(), st.container(), st.container()
        tool = _render_measure_tool(repo, storage, actor, case, image, dicom, bar, stats_slot, inputs_slot)
        with image_slot:
            _show_main(gray, window, boxes, [_to_overlay(m) for m in measurements] + tool.previews, image, dicom, tool)
            st.caption("노란 박스: 정답 표시 · 분홍색: 저장된 측정 · 초록색: 지금 찍는 측정(저장 전)")
    roi = tool.roi

    tab_box, tab_run, tab_hist = st.tabs(["박스 편집", "영상 처리", "이력"])
    with tab_box:
        _render_box_editor(repo, storage, actor, case, image, annotations, dicom)
    with tab_run:
        _render_processing(repo, storage, actor, case, image, dicom, gray, level, width, window, boxes, roi)
    with tab_hist:
        _render_history(repo, storage, actor, image, window)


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


def _show_main(gray, window: ViewWindow, boxes, overlays, image, dicom, tool) -> None:
    """메인 영상. 측정할 수 있는 사용자에게는 클릭을 받는 부품으로 그리고, 그린 크기·보이는 영역을 기록해
    다음 클릭을 원본 좌표로 바꿀 때 쓴다(클릭은 이번에 그린 영상 위에서 일어난다)."""
    rgb = render_view(gray, window, boxes, measures=overlays)
    if tool.click_key is None or _click_image is None:
        st.image(rgb, width=rgb.shape[1])
        return
    st.session_state[_view_key(image.image_id)] = (window, rgb.shape[1], rgb.shape[0], dicom.meta.columns, dicom.meta.rows)
    _click_image(
        rgb, key=tool.click_key, width="content", image_format="JPEG", jpeg_quality=90, cursor="crosshair",
        on_click=tool.on_click,
    )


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
    st.markdown("#### 측정")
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


def _render_measure_tool(repo, storage, actor, case, image, dicom, bar, stats_slot, inputs_slot) -> _Tool:
    """영상 위 측정 도구: 모드(거리 / 넓이·ROI) → 영상을 두 번 클릭 → 미리보기 → 저장.

    bar(영상 위): 모드, 버튼, 안내. stats_slot(영상 아래): ROI 통계. inputs_slot: 좌표 직접 입력(접힘).
    """
    spacing = dicom.meta.pixel_spacing
    with bar:
        if spacing is None:
            st.warning(NO_SPACING_NOTICE)
        else:
            st.caption(f"이 영상의 PixelSpacing: 행 {spacing[0]:g} mm × 열 {spacing[1]:g} mm (영상마다 다릅니다)")
    if not can(actor, ANNOTATION_EDIT, case):
        with bar:
            st.info("측정은 관리자와 담당 검토자만 추가·삭제할 수 있습니다. 저장된 측정은 영상과 목록에서 볼 수 있습니다.")
        return _Tool()

    cols, rows = dicom.meta.columns, dicom.meta.rows
    with bar:
        c_mode, c_reset, c_save = st.columns([3, 1, 1], vertical_alignment="bottom")
    kind = c_mode.radio(
        "측정 도구", [KIND_DISTANCE, KIND_AREA], format_func=TOOL_LABELS.get, horizontal=True,
        key=f"mkind-{image.image_id}",
    )
    k = f"{image.image_id}-{kind}"
    keys = _input_keys(image.image_id, kind)
    if st.session_state.pop(f"mreset-{k}", False):  # 저장한 직후: 입력칸이 그려지기 전에 비운다
        _clear_measure(image.image_id, kind)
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

    coords = values if all(v is not None for v in values.values()) else None
    text = shown = ""
    roi = None
    if coords is not None:
        try:
            if kind == KIND_DISTANCE:
                r = measure_distance((coords["x1"], coords["y1"]), (coords["x2"], coords["y2"]), spacing, cols, rows)
                text, shown = _overlay_text(kind, r.value, r.unit, None, None), format_measurement(kind, r.value, r.unit)
            else:
                box = Box(coords["x"], coords["y"], coords["width"], coords["height"])
                r = measure_area(box, spacing, cols, rows)
                text = _overlay_text(kind, r.value, r.unit, r.width, r.height)
                shown = format_measurement(kind, r.value, r.unit, r.width, r.height)
                roi = _render_roi_stats(stats_slot, dicom, box)
        except (MeasureError, ValueError) as err:
            with bar:
                st.caption(f"미리보기 없음: {err}")
            coords = None
    if coords is not None:
        previews.append(MeasureOverlay(kind, coords, text, pending=True))

    clickable = _click_image is not None
    with bar:
        if first is not None:
            st.caption(f"첫 점 ({first[0]:g}, {first[1]:g})을 찍었습니다. 두 번째 점을 클릭하세요.")
        elif coords is not None:
            st.caption(f"미리보기(초록색): {shown}. 저장하면 서버가 다시 계산해 기록합니다. 다시 클릭하면 새로 찍습니다.")
        elif clickable:
            how = "시작점과 끝점" if kind == KIND_DISTANCE else "사각형의 두 모서리(대각선 양 끝)"
            st.caption(f"영상 위에서 {how}을 차례로 클릭하세요.")
        else:
            st.caption("클릭 측정 부품이 설치되지 않았습니다(pip install -r requirements.txt). 아래 칸에 좌표를 입력해 측정할 수 있습니다.")
    c_reset.button(
        "다시 찍기", key=f"mclear-{k}", on_click=_clear_measure, args=(image.image_id, kind),
        disabled=first is None and coords is None, width="stretch",
    )
    if c_save.button("측정 저장", type="primary", key=f"msave-{k}", disabled=coords is None, width="stretch"):
        try:
            if kind == KIND_DISTANCE:
                add_distance(repo, storage, actor, image_id=image.image_id, **coords)
            else:
                add_area(repo, storage, actor, image_id=image.image_id, **coords)
        except (MeasurementEditError, PermissionDenied) as err:
            with bar:
                st.error(err.message)
        else:
            st.session_state[f"mreset-{k}"] = True
            st.toast("측정을 저장했습니다.")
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


def _render_roi_stats(slot, dicom, box: Box) -> dict | None:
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
        with st.expander("처리 이력에 넣는 형태 (roi, features)"):
            st.json({"roi": roi, "features": stats_to_dict(stats)})
    return roi


# ---------------------------------------------------------------- 박스 편집


def _render_box_editor(repo, storage, actor, case, image, annotations, dicom) -> None:
    if not can(actor, ANNOTATION_EDIT, case):
        st.info("박스는 관리자와 담당 검토자만 고칠 수 있습니다.")
        return
    st.caption(f"좌표는 원본 픽셀 기준입니다. (가로 0–{dicom.meta.columns}, 세로 0–{dicom.meta.rows}, 왼쪽 위가 원점)")
    options = [None, *[a.annotation_id for a in annotations]]
    names = {a.annotation_id: f"{n}. {a.label} ({a.x:g}, {a.y:g}, {a.width:g}×{a.height:g})" for n, a in enumerate(annotations, 1)}
    chosen = st.selectbox(
        "수정할 박스", options, format_func=lambda v: "새 박스 추가" if v is None else names[v], key=f"box-sel-{image.image_id}"
    )
    current = next((a for a in annotations if a.annotation_id == chosen), None)
    k = f"{image.image_id}-{chosen}"
    c = st.columns(4)
    x = c[0].number_input("x", min_value=0.0, value=float(current.x) if current else 0.0, step=1.0, key=f"bx-{k}")
    y = c[1].number_input("y", min_value=0.0, value=float(current.y) if current else 0.0, step=1.0, key=f"by-{k}")
    w = c[2].number_input("width", min_value=0.0, value=float(current.width) if current else 10.0, step=1.0, key=f"bw-{k}")
    h = c[3].number_input("height", min_value=0.0, value=float(current.height) if current else 10.0, step=1.0, key=f"bh-{k}")
    label = st.text_input("라벨", value=current.label if current else "lung opacity", key=f"bl-{k}")

    b1, b2, _ = st.columns([1, 1, 4])
    try:
        if b1.button("저장", type="primary", key=f"bsave-{k}"):
            if current is None:
                add_box(repo, storage, actor, image_id=image.image_id, x=x, y=y, width=w, height=h, label=label)
            else:
                update_box(repo, storage, actor, current.annotation_id, x=x, y=y, width=w, height=h, label=label)
            st.session_state.pop(f"box-sel-{image.image_id}", None)
            st.toast("박스를 저장했습니다.")
            st.rerun()
        if current is not None and b2.button("삭제", key=f"bdel-{k}"):
            delete_box(repo, actor, current.annotation_id)
            st.session_state.pop(f"box-sel-{image.image_id}", None)
            st.toast("박스를 삭제했습니다.")
            st.rerun()
    except (AnnotationEditError, PermissionDenied) as err:
        st.error(err.message)


# ---------------------------------------------------------------- 영상 처리


def _render_processing(repo, storage, actor, case, image, dicom, gray, level, width, window, boxes, roi) -> None:
    if not can(actor, RUN_EXECUTE, case):
        st.info("처리 실행은 관리자와 담당 검토자만 할 수 있습니다. 이력 탭에서 이전 결과는 볼 수 있습니다.")
        return
    algorithm = st.radio("알고리즘", [MEDIAN, CLAHE, OTSU], format_func=ALGORITHM_LABELS.get, horizontal=True, key=f"alg-{image.image_id}")
    params: dict = {}
    if algorithm == MEDIAN:
        params["kernel_size"] = int(st.number_input("커널 크기 (3 이상의 홀수)", min_value=1, value=3, step=2, key="p-k"))
    elif algorithm == CLAHE:
        a, b = st.columns(2)
        params["clip_limit"] = float(a.number_input("clip_limit (0보다 큼)", min_value=0.1, value=2.0, step=0.5, key="p-c"))
        params["tile_grid_size"] = int(b.number_input("tile_grid_size (칸 수)", min_value=1, value=8, step=1, key="p-t"))
    else:
        st.caption("Otsu는 파라미터가 없습니다. 임계값은 자동으로 정해집니다.")
    st.caption(f"현재 windowing(중심 {level:g}, 폭 {width:g})을 적용한 8비트 영상에 처리하며, 이 값도 기록됩니다.")
    use_roi = False
    if roi:
        use_roi = st.checkbox(
            "넓이·ROI로 찍은 사각형을 기록하고 결과 영상의 ROI 통계를 특징값에 넣기", value=True, key=f"useroi-{image.image_id}"
        )
    else:
        st.caption("영상 위 도구에서 넓이·ROI 사각형을 찍으면 그 영역을 함께 기록할 수 있습니다.")

    # 마지막 실행 결과는 session_state에 실행 ID로 남겨, 다른 위젯을 움직여도 비교 화면이 사라지지 않게 한다.
    last_key = f"lastrun-{image.image_id}"
    if st.button("처리 실행", type="primary", key=f"run-{image.image_id}"):
        try:
            with st.spinner("처리 중입니다..."):
                outcome = run_processing(
                    repo, storage, actor, image_id=image.image_id, algorithm=algorithm, params=params,
                    level=level, width=width, roi=(roi["x"], roi["y"], roi["width"], roi["height"]) if use_roi and roi else None,
                )
        except (ProcessingError, PermissionDenied) as err:
            st.error(err.message)
            return
        st.session_state[last_key] = outcome.run.run_id
        st.success("같은 조건의 기존 결과를 불러왔습니다." if outcome.reused else "처리를 마치고 이력에 저장했습니다.")

    last_id = st.session_state.get(last_key)
    if not last_id:
        return
    try:
        run, result = load_run_result(repo, storage, actor, last_id)
    except (ProcessingError, PermissionDenied) as err:
        st.session_state.pop(last_key, None)
        st.error(err.message)
        return
    used = run.params.get("window") or {}  # 실행할 때의 windowing 값 (보이는 영역 `window`와 다르다)
    if "level" in used and "width" in used:
        st.caption(
            f"최근 실행 결과입니다. 결과는 실행할 때의 windowing(중심 {used['level']:g}, 폭 {used['width']:g})으로, "
            "원본은 지금 슬라이더 값으로 보입니다."
        )
    else:
        st.caption("최근 실행 결과입니다.")
    _compare(gray, result, window, boxes, run)


def _compare(original, result, window: ViewWindow, boxes, run) -> None:
    a, b = st.columns(2)
    with a:
        st.markdown("**원본 (windowing 적용)**")
        _show(original, window, boxes)
    with b:
        st.markdown(f"**결과 · {ALGORITHM_LABELS.get(run.algorithm, run.algorithm)}**")
        _show(result, window)
    st.json({"params": run.params, "roi": run.roi, "features": run.features, "version": run.version})


# ---------------------------------------------------------------- AI 추론

_JUDGMENT_COLORS = {"suspect": "red", "normal": "green", "hold": "orange"}


def _render_ai(repo, storage, actor, case, image) -> None:
    st.markdown("#### AI 참고 의견")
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
