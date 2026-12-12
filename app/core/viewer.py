"""뷰어용 순수 함수: 확대·축소, 박스 겹쳐 그리기, ROI 결과 dict.

streamlit, firebase_admin을 import하지 않는다.
박스는 원본 픽셀 좌표로 저장되어 있고, 그릴 때만 `core.annotations.box_to_screen`으로 화면 좌표로 바꾼다.
"""

from __future__ import annotations

import cv2
import numpy as np

from app.core.annotations import Box, box_to_screen
from app.core.roi import RoiStats

MIN_ZOOM, MAX_ZOOM = 0.25, 4.0

_BOX_COLOR = (255, 200, 0)  # RGB
_ROI_COLOR = (0, 220, 255)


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
