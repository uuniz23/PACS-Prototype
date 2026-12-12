"""거리·넓이 측정 계산. 순수 함수만 둔다(streamlit, firebase_admin을 import하지 않는다).

## 규칙

- 입력 좌표는 원본 영상의 픽셀 좌표다. x = 가로(열), y = 세로(행) (annotations.py와 같다).
- PixelSpacing = (행 간격, 열 간격) mm. DICOM 값 그대로다.
  가로 차이(dx)에는 열 간격, 세로 차이(dy)에는 행 간격을 곱한다.
- 거리 = sqrt((dx × 열 간격)² + (dy × 행 간격)²)
- 넓이 = (폭 × 열 간격) × (높이 × 행 간격)
- PixelSpacing이 None이면 픽셀 단위(px, px²)로 계산하고 `calibrated=False`로 알린다.
  화면은 이때 "실제 크기를 알 수 없음"을 보여 준다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from app.core.annotations import AnnotationError, Box, validate_box

KIND_DISTANCE = "distance"
KIND_AREA = "area"
KINDS = (KIND_DISTANCE, KIND_AREA)

UNIT_MM = "mm"
UNIT_MM2 = "mm2"
UNIT_PX = "px"
UNIT_PX2 = "px2"
UNITS = (UNIT_MM, UNIT_MM2, UNIT_PX, UNIT_PX2)

# 단위 → 화면에 보일 글자
UNIT_LABELS = {UNIT_MM: "mm", UNIT_MM2: "mm²", UNIT_PX: "px", UNIT_PX2: "px²"}

KIND_LABELS = {KIND_DISTANCE: "거리", KIND_AREA: "넓이"}

NO_SPACING_NOTICE = "실제 크기를 알 수 없어 픽셀 단위로 표시합니다"


class MeasureError(ValueError):
    """측정할 수 없는 입력(영상 밖, 같은 두 점, 잘못된 PixelSpacing 등)."""


@dataclass(frozen=True)
class DistanceResult:
    value: float  # 거리
    unit: str  # UNIT_MM 또는 UNIT_PX
    calibrated: bool  # False면 PixelSpacing이 없어 픽셀 단위


@dataclass(frozen=True)
class AreaResult:
    value: float  # 넓이
    unit: str  # UNIT_MM2 또는 UNIT_PX2
    width: float  # 폭 (mm 또는 px)
    height: float  # 높이 (mm 또는 px)
    length_unit: str  # 폭·높이의 단위: UNIT_MM 또는 UNIT_PX
    calibrated: bool


def check_spacing(pixel_spacing) -> tuple[float, float] | None:
    """PixelSpacing(행 간격, 열 간격)을 검사한다. None은 그대로 None(알 수 없음).

    오류: MeasureError — 값이 둘이 아님, 숫자가 아님(bool 포함), 0 이하, NaN·무한대
    """
    if pixel_spacing is None:
        return None
    try:
        row, col = pixel_spacing
    except (TypeError, ValueError) as exc:
        raise MeasureError(f"PixelSpacing은 (행 간격, 열 간격) 두 값이어야 합니다. (입력: {pixel_spacing!r})") from exc
    for name, v in (("행 간격", row), ("열 간격", col)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise MeasureError(f"PixelSpacing의 {name}은 0보다 큰 숫자여야 합니다. (입력: {v!r})")
    return float(row), float(col)


def _check_point(name: str, point, image_width: int, image_height: int) -> tuple[float, float]:
    try:
        x, y = point
    except (TypeError, ValueError) as exc:
        raise MeasureError(f"{name}은(는) (x, y) 두 값이어야 합니다. (입력: {point!r})") from exc
    for axis, v in (("x", x), ("y", y)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise MeasureError(f"{name}의 {axis}는 유한한 숫자여야 합니다. (입력: {v!r})")
    for axis, v in (("image_width", image_width), ("image_height", image_height)):
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise MeasureError(f"{axis}는 1 이상의 정수여야 합니다. (입력: {v!r})")
    if not (0 <= x <= image_width and 0 <= y <= image_height):
        raise MeasureError(
            f"{name}이(가) 영상 밖에 있습니다. (x={x}, y={y}, 영상 가로={image_width}, 세로={image_height})"
        )
    return float(x), float(y)


def measure_distance(p1, p2, pixel_spacing, image_width: int, image_height: int) -> DistanceResult:
    """두 점 사이 거리. 점은 원본 픽셀 좌표 (x, y).

    오류: MeasureError — 점이 영상 밖, 두 점이 같음, PixelSpacing이 잘못됨
    """
    spacing = check_spacing(pixel_spacing)
    x1, y1 = _check_point("첫 번째 점", p1, image_width, image_height)
    x2, y2 = _check_point("두 번째 점", p2, image_width, image_height)
    if (x1, y1) == (x2, y2):
        raise MeasureError("두 점이 같아 거리를 잴 수 없습니다.")
    dx, dy = x2 - x1, y2 - y1
    if spacing is None:
        return DistanceResult(math.hypot(dx, dy), UNIT_PX, False)
    row_mm, col_mm = spacing
    return DistanceResult(math.hypot(dx * col_mm, dy * row_mm), UNIT_MM, True)


def measure_area(box: Box, pixel_spacing, image_width: int, image_height: int) -> AreaResult:
    """사각 영역의 폭·높이·넓이. 박스는 원본 픽셀 좌표.

    오류: MeasureError — 박스가 영상 밖이거나 값이 잘못됨(validate_box 기준), PixelSpacing이 잘못됨
    """
    spacing = check_spacing(pixel_spacing)
    try:
        box = validate_box(box, image_width, image_height)
    except AnnotationError as exc:
        raise MeasureError(str(exc)) from exc
    if spacing is None:
        return AreaResult(box.width * box.height, UNIT_PX2, box.width, box.height, UNIT_PX, False)
    row_mm, col_mm = spacing
    w_mm, h_mm = box.width * col_mm, box.height * row_mm
    return AreaResult(w_mm * h_mm, UNIT_MM2, w_mm, h_mm, UNIT_MM, True)


# ---------------------------------------------------------------- 화면 표시용


def round_distance(value: float) -> float:
    """거리 표시용: 소수점 1자리."""
    return round(value, 1)


def format_distance(value: float, unit: str) -> str:
    """예: '45.2 mm', '120.0 px'."""
    return f"{round_distance(value):.1f} {UNIT_LABELS.get(unit, unit)}"


def format_area(value: float, unit: str, width: float | None = None, height: float | None = None) -> str:
    """mm²는 cm²로 같이 보여 준다. 예: '32.1 × 28.4 mm (9.1 cm²)'. px²는 '3,000 px²'."""
    if unit == UNIT_MM2:
        cm2 = f"{value / 100:.1f} cm²"
        if width is not None and height is not None:
            return f"{width:.1f} × {height:.1f} mm ({cm2})"
        return f"{value:.1f} mm² ({cm2})"
    if width is not None and height is not None:
        return f"{width:.0f} × {height:.0f} px ({value:,.0f} px²)"
    return f"{value:,.0f} {UNIT_LABELS.get(unit, unit)}"


def format_measurement(kind: str, value: float, unit: str, width: float | None = None, height: float | None = None) -> str:
    """측정 한 건의 표시 문구. 거리는 '45.2 mm', 넓이는 '32.1 × 28.4 mm (9.1 cm²)'."""
    if kind == KIND_AREA:
        return format_area(value, unit, width, height)
    return format_distance(value, unit)
