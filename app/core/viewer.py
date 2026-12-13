"""뷰어용 순수 함수: 확대·축소, 보이는 영역 계산, 박스·측정 겹쳐 그리기, ROI 결과 dict.

streamlit, firebase_admin을 import하지 않는다.
박스는 원본 픽셀 좌표로 저장되어 있고, 그릴 때만 `core.annotations.box_to_screen`으로 화면 좌표로 바꾼다.

화면 표시(`view_window` → `render_view`)
- Streamlit은 칸보다 큰 영상을 칸 너비로 줄여 보여 준다. 그래서 영상을 크게 만드는 방식으로는 확대가 안 된다.
- 확대(배율 > 1)하면 원본의 일부(가로·세로 1/배율)만 잘라 같은 너비(DISPLAY_WIDTH)로 그린다.
  보이는 위치는 가로·세로 위치(0~1, 가운데 0.5)로 옮긴다.
- 축소(배율 < 1)하면 전체 영상을 DISPLAY_WIDTH × 배율 너비로 작게 그린다.
- 항상 비슷한 크기로 그리므로 박스 선과 측정 글자가 원본 크기와 상관없이 읽힌다.
"""

from __future__ import annotations

import cv2
import numpy as np

from dataclasses import dataclass

from app.core.annotations import Box, box_to_screen, point_to_screen
from app.core.roi import RoiStats

MIN_ZOOM, MAX_ZOOM = 0.25, 4.0
DISPLAY_WIDTH = 900  # 배율 1에서 그리는 영상 너비(px). 화면 칸 너비와 비슷하게 둬야 글자가 읽힌다

_BOX_COLOR = (255, 200, 0)  # RGB
_ROI_COLOR = (0, 220, 255)
_MEASURE_COLOR = (255, 60, 220)  # 측정: 정답 박스(노랑 실선)와 구분되도록 분홍색, 사각형은 점선
_PENDING_COLOR = (80, 255, 120)  # 아직 저장하지 않은 측정 미리보기


def zoom_image(gray: np.ndarray, zoom: float) -> np.ndarray:
    """uint8 2차원 영상을 zoom배로 확대·축소한다(원본 배열은 바뀌지 않는다)."""
    if not isinstance(gray, np.ndarray) or gray.ndim != 2 or gray.size == 0:
        raise ValueError("2차원 영상이 필요합니다.")
    if not MIN_ZOOM <= zoom <= MAX_ZOOM:
        raise ValueError(f"배율은 {MIN_ZOOM}~{MAX_ZOOM}배여야 합니다. (입력: {zoom})")
    h, w = gray.shape
    size = (max(1, round(w * zoom)), max(1, round(h * zoom)))
    interp = cv2.INTER_AREA if zoom < 1 else cv2.INTER_LINEAR
    return cv2.resize(np.ascontiguousarray(gray), size, interpolation=interp)


@dataclass(frozen=True)
class ViewWindow:
    """화면에 보여 줄 원본 영역과 그리는 배율. 원본 좌표 (x, y)는 화면에서 ((x - x0) × scale, (y - y0) × scale)."""

    x0: int
    y0: int
    width: int  # 원본 픽셀
    height: int
    scale: float  # 화면 픽셀 / 원본 픽셀

    @property
    def offset(self) -> tuple[float, float]:
        return (float(self.x0), float(self.y0))


def view_window(
    cols: int,
    rows: int,
    zoom: float,
    center_x: float = 0.5,
    center_y: float = 0.5,
    display_width: int = DISPLAY_WIDTH,
) -> ViewWindow:
    """배율과 보이는 위치(0~1)로 보여 줄 원본 영역을 정한다. 영역은 영상 밖으로 나가지 않는다."""
    if cols <= 0 or rows <= 0:
        raise ValueError("영상 크기가 올바르지 않습니다.")
    if not MIN_ZOOM <= zoom <= MAX_ZOOM:
        raise ValueError(f"배율은 {MIN_ZOOM}~{MAX_ZOOM}배여야 합니다. (입력: {zoom})")
    if display_width <= 0:
        raise ValueError("그리는 너비는 0보다 커야 합니다.")
    if zoom <= 1:
        return ViewWindow(0, 0, cols, rows, display_width * zoom / cols)
    w, h = max(1, round(cols / zoom)), max(1, round(rows / zoom))
    cx = min(max(float(center_x), 0.0), 1.0) * cols
    cy = min(max(float(center_y), 0.0), 1.0) * rows
    x0 = int(min(max(round(cx - w / 2), 0), cols - w))
    y0 = int(min(max(round(cy - h / 2), 0), rows - h))
    return ViewWindow(x0, y0, w, h, display_width / w)


CORNERS = ("tl", "tr", "bl", "br")


def _ascii(text: str) -> str:
    """OpenCV 글꼴은 ASCII만 그린다. 그 밖의 글자는 ?로 바꾼다."""
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)


def draw_corner_text(rgb: np.ndarray, corners: dict[str, list[str]]) -> np.ndarray:
    """PACS처럼 영상 네 모서리에 정보 글자를 쓴 복사본을 돌려준다.

    corners: {"tl"|"tr"|"bl"|"br": [줄, ...]}. 오른쪽 모서리는 오른쪽 정렬, 아래 모서리는 아래에서 위로 쌓는다.
    밝은 글자에 검은 테두리를 둘러 어떤 밝기의 영상 위에서도 읽힌다. 글자 크기는 영상 너비에 맞춘다.
    좌표·크기는 바뀌지 않으므로 클릭 좌표 변환에 영향이 없다.
    """
    out = np.ascontiguousarray(rgb).copy()
    h, w = out.shape[:2]
    scale = min(max(w / 1500, 0.35), 0.7)
    thick = 1
    line_h = int(cv2.getTextSize("Ag", cv2.FONT_HERSHEY_SIMPLEX, scale, thick)[0][1] * 1.9) + 1
    pad = max(int(w * 0.012), 4)
    for corner, lines in corners.items():
        if corner not in CORNERS:
            raise ValueError(f"모서리 이름이 잘못되었습니다: {corner}")
        lines = [_ascii(t) for t in lines if t]
        if corner.startswith("b"):
            lines = list(reversed(lines))
        for i, text in enumerate(lines):
            tw = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)[0][0]
            x = pad if corner.endswith("l") else w - pad - tw
            y = pad + line_h * (i + 1) - line_h // 4 if corner.startswith("t") else h - pad - line_h * i
            # 테두리: 같은 굵기로 주변 8칸에 검게 찍는다(굵기를 바꾸면 OpenCV 글자 간격이 달라져 끝이 번진다)
            for dx, dy in ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)):
                cv2.putText(out, text, (x + dx, y + dy), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick, cv2.LINE_AA)
            cv2.putText(out, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (220, 230, 242), thick, cv2.LINE_AA)
    return out


def click_to_original(
    value: object, window: ViewWindow, shown_width: int, shown_height: int, cols: int, rows: int
) -> tuple[float, float] | None:
    """영상을 클릭한 위치(화면 좌표)를 원본 픽셀 좌표 (x, y)로 바꾼다.

    `value`는 클릭 부품(streamlit-image-coordinates)이 돌려준 dict다:
    클릭 위치 x, y와 화면에 실제로 보인 영상 크기 width, height(칸이 좁으면 줄어든다).
    화면 좌표 → 그린 영상 좌표(shown_width/height 비율) → 원본 좌표(window.scale, offset) 순서로 바꾼다.
    영상 밖 좌표는 가장자리로 맞춘다. 소수 첫째 자리까지. 값이 없거나 이상하면 None.
    """
    if not isinstance(value, dict):
        return None
    try:
        x, y = float(value["x"]), float(value["y"])
        disp_w, disp_h = float(value["width"]), float(value["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(np.isfinite(v) for v in (x, y, disp_w, disp_h)) or disp_w <= 0 or disp_h <= 0:
        return None
    ox = window.x0 + x * (shown_width / disp_w) / window.scale
    oy = window.y0 + y * (shown_height / disp_h) / window.scale
    return round(min(max(ox, 0.0), float(cols)), 1), round(min(max(oy, 0.0), float(rows)), 1)


def measure_click(kind: str, first: tuple[float, float] | None, point: tuple[float, float]):
    """측정 도구에서 영상을 한 번 클릭했을 때의 다음 상태를 돌려준다: (첫 점, 좌표).

    - 첫 점이 없으면: 이 점이 첫 점이 되고 좌표는 아직 없다 → (point, None)
    - 첫 점이 있으면: 두 점으로 측정 좌표를 만들고 처음으로 돌아간다 → (None, coords)
      거리는 {"x1","y1","x2","y2"}, 넓이는 두 점을 대각선 양 끝으로 하는 사각형 {"x","y","width","height"}.
    """
    if first is None:
        return point, None
    (x1, y1), (x2, y2) = first, point
    if kind == "distance":
        return None, {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
    box = rect_from_drag(x1, y1, x2, y2)
    return None, {"x": box.x, "y": box.y, "width": box.width, "height": box.height}


def rect_from_drag(x1: float, y1: float, x2: float, y2: float) -> Box:
    """두 점(사각형의 대각선 양 끝)으로 사각형을 만든다. 어느 방향으로 끌어도 왼쪽 위가 (x, y)다."""
    return Box(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))


def roi_from_rect(box: Box, cols: int, rows: int) -> dict | None:
    """사각형을 ROI 통계용 정수 영역(roi_to_dict 형태)으로. 걸친 픽셀을 모두 포함한다. 1픽셀보다 작으면 None."""
    x0 = max(int(np.floor(box.x)), 0)
    y0 = max(int(np.floor(box.y)), 0)
    x1 = min(int(np.ceil(box.x + box.width)), cols)
    y1 = min(int(np.ceil(box.y + box.height)), rows)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return roi_to_dict(x0, y0, x1 - x0, y1 - y0)


def render_view(
    gray: np.ndarray,
    window: ViewWindow,
    boxes: list[Box] | None = None,
    *,
    rois: list[Box] | None = None,
    measures: list[MeasureOverlay] | None = None,
) -> np.ndarray:
    """보이는 영역만 잘라 window.scale로 그리고, 박스·ROI·측정을 겹쳐 그린 RGB 영상을 돌려준다."""
    if not isinstance(gray, np.ndarray) or gray.ndim != 2 or gray.size == 0:
        raise ValueError("2차원 영상이 필요합니다.")
    crop = gray[window.y0 : window.y0 + window.height, window.x0 : window.x0 + window.width]
    if crop.size == 0:
        raise ValueError("보이는 영역이 영상 밖입니다.")
    h, w = crop.shape
    size = (max(1, round(w * window.scale)), max(1, round(h * window.scale)))
    interp = cv2.INTER_AREA if window.scale < 1 else cv2.INTER_LINEAR
    shown = cv2.resize(np.ascontiguousarray(crop), size, interpolation=interp)
    rgb = overlay_boxes(shown, boxes or [], window.scale, rois=rois, offset=window.offset)
    if measures:
        rgb = overlay_measurements(rgb, measures, window.scale, offset=window.offset)
    return rgb


def overlay_boxes(
    gray: np.ndarray,
    boxes: list[Box],
    zoom: float,
    *,
    rois: list[Box] | None = None,
    offset: tuple[float, float] = (0.0, 0.0),
) -> np.ndarray:
    """확대한 영상 위에 박스(정답 표시)와 ROI를 겹쳐 그린 RGB 영상을 돌려준다.

    입력 gray는 이미 확대된 영상이고, boxes는 원본 좌표이다. 화면 좌표 = (원본 좌표 - offset) × zoom.
    offset은 영상의 일부만 잘라 그릴 때 잘라 낸 영역의 왼쪽 위(원본 좌표)다. 영역 밖 박스는 잘려 그려진다.
    """
    rgb = cv2.cvtColor(np.ascontiguousarray(gray), cv2.COLOR_GRAY2RGB)
    for group, color in ((boxes, _BOX_COLOR), (rois or [], _ROI_COLOR)):
        for box in group:
            s = box_to_screen(box, zoom, offset)
            p0 = (round(s.x), round(s.y))
            p1 = (round(s.right) - 1, round(s.bottom) - 1)
            cv2.rectangle(rgb, p0, p1, color, 2)
    return rgb


def stats_to_dict(stats: RoiStats) -> dict:
    """ROI 통계를 runs.features에 넣을 수 있는 dict로."""
    return {
        "mean": stats.mean,
        "std": stats.std,
        "min": stats.min,
        "max": stats.max,
        "area": stats.area,
    }


def roi_to_dict(x: int, y: int, width: int, height: int) -> dict:
    """ROI 좌표(원본 픽셀 좌표)를 runs.roi에 넣을 수 있는 dict로."""
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


@dataclass(frozen=True)
class MeasureOverlay:
    """영상 위에 그릴 측정 한 건. coords는 원본 픽셀 좌표, text는 그릴 글자(영문·숫자만)."""

    kind: str  # "distance" 또는 "area"
    coords: dict[str, float]
    text: str
    pending: bool = False  # 저장 전 미리보기면 True


def _dashed_line(img: np.ndarray, p0: tuple[int, int], p1: tuple[int, int], color, dash: int = 8) -> None:
    length = float(np.hypot(p1[0] - p0[0], p1[1] - p0[1]))
    if length == 0:
        return
    steps = int(length // dash)
    for i in range(0, steps + 1, 2):
        a = i * dash / length
        b = min((i + 1) * dash, length) / length
        start = (round(p0[0] + (p1[0] - p0[0]) * a), round(p0[1] + (p1[1] - p0[1]) * a))
        end = (round(p0[0] + (p1[0] - p0[0]) * b), round(p0[1] + (p1[1] - p0[1]) * b))
        cv2.line(img, start, end, color, 2, cv2.LINE_AA)


def _label(img: np.ndarray, text: str, anchor: tuple[int, int], color) -> None:
    """글자 뒤에 검은 테두리를 둬서 밝은 영상 위에서도 읽히게 한다. 영상 밖으로 나가지 않게 위치를 맞춘다."""
    font, scale, thick = cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1
    (tw, th), base = cv2.getTextSize(text, font, scale, thick)
    h, w = img.shape[:2]
    x = int(min(max(anchor[0], 2), max(w - tw - 2, 2)))
    y = int(min(max(anchor[1], th + 2), max(h - base - 2, th + 2)))
    cv2.putText(img, text, (x, y), font, scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
    cv2.putText(img, text, (x, y), font, scale, color, thick, cv2.LINE_AA)


def overlay_measurements(
    rgb: np.ndarray, items: list[MeasureOverlay], zoom: float, *, offset: tuple[float, float] = (0.0, 0.0)
) -> np.ndarray:
    """측정을 겹쳐 그린 RGB 영상(복사본)을 돌려준다. 화면 좌표 = (원본 좌표 - offset) × zoom.

    거리는 선과 양 끝점, 넓이는 점선 사각형을 그리고 값 글자를 옆에 쓴다.
    좌표는 원본 기준이라 확대·축소를 바꿔도 같은 위치를 가리킨다.
    """
    out = np.ascontiguousarray(rgb).copy()
    for item in items:
        color = _PENDING_COLOR if item.pending else _MEASURE_COLOR
        c = item.coords
        if item.kind == "distance":
            p0 = tuple(round(v) for v in point_to_screen(c["x1"], c["y1"], zoom, offset))
            p1 = tuple(round(v) for v in point_to_screen(c["x2"], c["y2"], zoom, offset))
            cv2.line(out, p0, p1, color, 2, cv2.LINE_AA)
            for p in (p0, p1):
                cv2.circle(out, p, 4, color, -1, cv2.LINE_AA)
            _label(out, item.text, ((p0[0] + p1[0]) // 2 + 6, (p0[1] + p1[1]) // 2 - 6), color)
        else:
            s = box_to_screen(Box(c["x"], c["y"], c["width"], c["height"]), zoom, offset)
            x0, y0, x1, y1 = round(s.x), round(s.y), round(s.right) - 1, round(s.bottom) - 1
            for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
                _dashed_line(out, a, b, color)
            _label(out, item.text, (x0, y0 - 6), color)
    return out
