"""뷰어용 순수 함수: 확대·축소, 박스 겹쳐 그리기, ROI 결과 dict.

streamlit, firebase_admin을 import하지 않는다.
박스는 원본 픽셀 좌표로 저장되어 있고, 그릴 때만 `core.annotations.box_to_screen`으로 화면 좌표로 바꾼다.
"""

from __future__ import annotations

import cv2
import numpy as np

from dataclasses import dataclass

from app.core.annotations import Box, box_to_screen, point_to_screen
from app.core.roi import RoiStats

MIN_ZOOM, MAX_ZOOM = 0.25, 4.0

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


def overlay_boxes(
    gray: np.ndarray,
    boxes: list[Box],
    zoom: float,
    *,
    rois: list[Box] | None = None,
) -> np.ndarray:
    """확대한 영상 위에 박스(정답 표시)와 ROI를 겹쳐 그린 RGB 영상을 돌려준다.

    입력 gray는 이미 확대된 영상이고, boxes는 원본 좌표이다. 화면 좌표 = 원본 좌표 × zoom.
    """
    rgb = cv2.cvtColor(np.ascontiguousarray(gray), cv2.COLOR_GRAY2RGB)
    for group, color in ((boxes, _BOX_COLOR), (rois or [], _ROI_COLOR)):
        for box in group:
            s = box_to_screen(box, zoom)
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


def overlay_measurements(rgb: np.ndarray, items: list[MeasureOverlay], zoom: float) -> np.ndarray:
    """측정을 겹쳐 그린 RGB 영상(복사본)을 돌려준다. 화면 좌표 = 원본 좌표 × zoom.

    거리는 선과 양 끝점, 넓이는 점선 사각형을 그리고 값 글자를 옆에 쓴다.
    좌표는 원본 기준이라 확대·축소를 바꿔도 같은 위치를 가리킨다.
    """
    out = np.ascontiguousarray(rgb).copy()
    for item in items:
        color = _PENDING_COLOR if item.pending else _MEASURE_COLOR
        c = item.coords
        if item.kind == "distance":
            p0 = tuple(round(v) for v in point_to_screen(c["x1"], c["y1"], zoom))
            p1 = tuple(round(v) for v in point_to_screen(c["x2"], c["y2"], zoom))
            cv2.line(out, p0, p1, color, 2, cv2.LINE_AA)
            for p in (p0, p1):
                cv2.circle(out, p, 4, color, -1, cv2.LINE_AA)
            _label(out, item.text, ((p0[0] + p1[0]) // 2 + 6, (p0[1] + p1[1]) // 2 - 6), color)
        else:
            s = box_to_screen(Box(c["x"], c["y"], c["width"], c["height"]), zoom)
            x0, y0, x1, y1 = round(s.x), round(s.y), round(s.right) - 1, round(s.bottom) - 1
            for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
                _dashed_line(out, a, b, color)
            _label(out, item.text, (x0, y0 - 6), color)
    return out
