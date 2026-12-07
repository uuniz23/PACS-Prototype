"""박스 라벨 읽기와 좌표 변환. 순수 함수만 둔다.

streamlit, firebase_admin을 import하지 않는다.

## 좌표 규칙 (ROI 통계 `app/core/roi.py`와 같은 기준)

- 원본 영상의 픽셀 좌표를 쓴다. 원점은 왼쪽 위, x는 가로(열), y는 세로(행)이다.
- 박스 = (x, y, width, height): 왼쪽 위 모서리 (x, y)와 크기. 오른쪽 아래는 (x + width, y + height).
- numpy 배열은 (행, 열) = (세로, 가로) 순서다. 박스 안 픽셀은 `image[y:y+height, x:x+width]`로 읽는다.
  x, y 순서와 배열 인덱스 순서가 반대이니 주의한다.
- 저장(annotations)은 항상 원본 좌표로 한다. 화면 좌표는 그릴 때만 바꿔서 쓴다(design.md 3절).

## RSNA 라벨 파일 (`stage_2_train_labels.csv`)

    patientId,x,y,width,height,Target
    0004cfab-14fd-4e49-80ba-63a80b6bddd6,,,,,0          ← 박스 없음(정상)
    00436515-870c-4b36-a041-de91049b9ab4,264.0,152.0,213.0,379.0,1
    00436515-870c-4b36-a041-de91049b9ab4,562.0,152.0,256.0,453.0,1   ← 같은 환자의 두 번째 박스

- 한 줄이 박스 하나다. 박스가 여러 개인 환자는 줄이 여러 개다.
- Target=0인 줄은 좌표가 비어 있다. Target=1인 줄은 좌표가 있다.
- x, y는 박스의 왼쪽 위 모서리다(Kaggle 데이터 설명 기준). 실제 영상에 그려 확인하는 방법은
  `scripts/check_boxes.py`를 쓴다.
"""

from __future__ import annotations

import csv
import io
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Union

LabelSource = Union[str, Path, bytes, IO[str], IO[bytes]]

REQUIRED_COLUMNS = ("patientId", "x", "y", "width", "height", "Target")


class AnnotationError(ValueError):
    """잘못된 라벨 파일 또는 박스."""


@dataclass(frozen=True)
class Box:
    """박스 하나. 좌표는 원본 영상의 픽셀 좌표(실수 허용)."""

    x: float  # 왼쪽 위 모서리의 가로 위치
    y: float  # 왼쪽 위 모서리의 세로 위치
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


@dataclass(frozen=True)
class LabelTable:
    """라벨 파일을 환자 ID별로 묶은 결과.

    boxes    환자 ID → 박스 튜플. 정상(Target=0) 환자는 빈 튜플이다.
    targets  환자 ID → 0 또는 1. 한 환자의 줄 중 하나라도 1이면 1이다.
    두 dict의 키는 같다(파일에 나온 모든 환자).
    """

    boxes: dict[str, tuple[Box, ...]]
    targets: dict[str, int]

    def boxes_for(self, patient_id: str) -> tuple[Box, ...] | None:
        """그 환자의 박스. 정상 환자면 빈 튜플, 파일에 없는 환자면 None."""
        return self.boxes.get(patient_id)

    def target_for(self, patient_id: str) -> int | None:
        """그 환자의 정답(0/1). 파일에 없는 환자면 None(정답 없음, 0과 다르다)."""
        return self.targets.get(patient_id)

    def counts(self) -> dict[str, int]:
        """환자 수와 박스 수 집계. 실제 파일이 예상과 맞는지 확인할 때 쓴다."""
        positive = sum(1 for t in self.targets.values() if t == 1)
        return {
            "patients": len(self.targets),
            "positive": positive,
            "negative": len(self.targets) - positive,
            "boxes": sum(len(b) for b in self.boxes.values()),
        }


# ---------------------------------------------------------------- 라벨 파일 읽기


def parse_labels(source: LabelSource) -> LabelTable:
    """RSNA 라벨 CSV를 읽어 환자 ID별 박스와 정답을 묶는다.

    입력: 파일 경로(str, Path), 파일 내용(bytes), 또는 읽기 가능한 파일 객체(텍스트·바이너리).
    오류: AnnotationError (줄 번호 포함)
        - 파일이 없거나 필요한 열이 없음
        - patientId가 비었음, Target이 0/1이 아님, 좌표가 숫자가 아님
        - Target=1인데 좌표가 비었음, Target=0인데 좌표가 있음
        - 좌표 일부만 비었음, 폭·높이가 0 이하, 좌표가 음수이거나 무한대
    빈 줄은 건너뛴다.
    """
    reader = csv.DictReader(_open_text(source))
    header = reader.fieldnames or []
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise AnnotationError(f"라벨 파일에 필요한 열이 없습니다: {', '.join(missing)}")

    boxes: dict[str, list[Box]] = {}
    targets: dict[str, int] = {}
    for row in reader:
        line = reader.line_num
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue  # 빈 줄
        pid = (row["patientId"] or "").strip()
        if not pid:
            raise AnnotationError(f"{line}번째 줄: patientId가 비어 있습니다.")
        target = _parse_target(row["Target"], line)
        box = _parse_box(row, line)
        if target == 1 and box is None:
            raise AnnotationError(f"{line}번째 줄: Target=1인데 박스 좌표가 비어 있습니다.")
        if target == 0 and box is not None:
            raise AnnotationError(f"{line}번째 줄: Target=0인데 박스 좌표가 있습니다.")

        boxes.setdefault(pid, [])
        if box is not None:
            boxes[pid].append(box)
        targets[pid] = max(targets.get(pid, 0), target)

    return LabelTable(boxes={k: tuple(v) for k, v in boxes.items()}, targets=targets)


def _open_text(source: LabelSource) -> Iterable[str]:
    if isinstance(source, (str, Path)):
        path = Path(source)
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError as exc:
            raise AnnotationError(f"라벨 파일을 찾을 수 없습니다: {path}") from exc
        return io.StringIO(text, newline="")
    if isinstance(source, bytes):
        return io.StringIO(source.decode("utf-8-sig"), newline="")
    data = source.read()
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return io.StringIO(data.lstrip("﻿"), newline="")


def _parse_target(value: str | None, line: int) -> int:
    text = (value or "").strip()
    if text in ("0", "1"):
        return int(text)
    if text in ("0.0", "1.0"):
        return int(float(text))
    raise AnnotationError(f"{line}번째 줄: Target은 0 또는 1이어야 합니다. (입력: {value!r})")


def _parse_box(row: dict, line: int) -> Box | None:
    raw = [(row[k] or "").strip() for k in ("x", "y", "width", "height")]
    if not any(raw):
        return None
    if not all(raw):
        raise AnnotationError(f"{line}번째 줄: 박스 좌표 중 일부만 비어 있습니다.")
    try:
        x, y, w, h = (float(v) for v in raw)
    except ValueError as exc:
        raise AnnotationError(f"{line}번째 줄: 박스 좌표가 숫자가 아닙니다. (입력: {raw})") from exc
    try:
        return make_box(x, y, w, h)
    except AnnotationError as exc:
        raise AnnotationError(f"{line}번째 줄: {exc}") from exc


# ---------------------------------------------------------------- 박스 만들기·검증


def make_box(x: float, y: float, width: float, height: float) -> Box:
    """값을 검사해 Box를 만든다. 영상 크기와 상관없는 검사만 한다(영상 범위는 validate_box).

    오류: AnnotationError — 숫자가 아님(bool 포함), NaN·무한대, x·y가 음수, 폭·높이가 0 이하
    """
    values = {"x": x, "y": y, "width": width, "height": height}
    for name, v in values.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise AnnotationError(f"{name}는 유한한 숫자여야 합니다. (입력: {v!r})")
    if width <= 0 or height <= 0:
        raise AnnotationError(f"박스 폭·높이는 0보다 커야 합니다. (width={width}, height={height})")
    if x < 0 or y < 0:
        raise AnnotationError(f"박스 왼쪽 위 좌표는 0 이상이어야 합니다. (x={x}, y={y})")
    return Box(float(x), float(y), float(width), float(height))


def validate_box(box: Box, image_width: int, image_height: int, *, clip: bool = False) -> Box:
    """박스가 영상 안에 있는지 검사한다. 박스를 저장하기 전에 부른다.

    입력:
        box           원본 좌표의 박스
        image_width   영상 가로 픽셀 수(= 배열의 열 수 = DicomMeta.columns)
        image_height  영상 세로 픽셀 수(= 배열의 행 수 = DicomMeta.rows)
        clip          False(기본)면 영상 밖으로 나간 박스는 오류, True면 영상 안쪽만 남긴다
    반환: 검사를 통과한 박스(clip=True면 잘라낸 박스).
    오류: AnnotationError
        - 영상 크기가 1 이상의 정수가 아님
        - 박스 값이 잘못됨(make_box와 같은 검사)
        - clip=False인데 영상 밖으로 나감
        - clip=True인데 잘라낸 뒤 남는 영역이 없음(영상과 겹치지 않음)
    """
    for name, v in (("image_width", image_width), ("image_height", image_height)):
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise AnnotationError(f"{name}는 1 이상의 정수여야 합니다. (입력: {v!r})")

    # 화면에서 끌어 그린 박스는 음수 좌표가 나올 수 있으므로, clip일 때는 x·y 음수를 먼저 허용한다.
    for name, v in (("x", box.x), ("y", box.y), ("width", box.width), ("height", box.height)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise AnnotationError(f"{name}는 유한한 숫자여야 합니다. (입력: {v!r})")
    if box.width <= 0 or box.height <= 0:
        raise AnnotationError(f"박스 폭·높이는 0보다 커야 합니다. (width={box.width}, height={box.height})")

    if clip:
        x0, y0 = max(box.x, 0.0), max(box.y, 0.0)
        x1, y1 = min(box.right, float(image_width)), min(box.bottom, float(image_height))
        if x0 >= x1 or y0 >= y1:
            raise AnnotationError("박스가 영상과 겹치지 않습니다.")
        return Box(x0, y0, x1 - x0, y1 - y0)

    if box.x < 0 or box.y < 0 or box.right > image_width or box.bottom > image_height:
        raise AnnotationError(
            f"박스가 영상 밖으로 나갑니다. (박스 x={box.x}..{box.right}, y={box.y}..{box.bottom}, "
            f"영상 가로={image_width}, 세로={image_height})"
        )
    return box


def pixel_rect(box: Box) -> tuple[int, int, int, int]:
    """박스가 걸치는 픽셀을 모두 덮는 정수 사각형 (x, y, width, height).

    왼쪽 위는 내림, 오른쪽 아래는 올림한다. ROI 통계(`roi_stats`)나 배열 자르기에 넘길 때 쓴다.
    """
    x0, y0 = math.floor(box.x), math.floor(box.y)
    x1, y1 = math.ceil(box.right), math.ceil(box.bottom)
    return x0, y0, x1 - x0, y1 - y0


# ---------------------------------------------------------------- 화면 좌표 ↔ 원본 좌표
#
# 화면 좌표 = (원본 좌표 - offset) × scale
# 원본 좌표 = 화면 좌표 ÷ scale + offset
#
# scale   확대·축소 배율. 2.0이면 2배 확대, 0.5면 절반 축소. 가로·세로가 다르면 (sx, sy)로 준다.
# offset  화면 왼쪽 위에 보이는 원본 좌표 (ox, oy). 확대해서 일부만 보일 때 쓴다. 기본 (0, 0).

Scale = Union[float, tuple[float, float]]


def _scales(scale: Scale) -> tuple[float, float]:
    sx, sy = scale if isinstance(scale, tuple) else (scale, scale)
    for name, v in (("scale_x", sx), ("scale_y", sy)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise AnnotationError(f"{name}는 0보다 큰 유한한 숫자여야 합니다. (입력: {v!r})")
    return float(sx), float(sy)


def _offset(offset: tuple[float, float]) -> tuple[float, float]:
    ox, oy = offset
    for name, v in (("offset_x", ox), ("offset_y", oy)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise AnnotationError(f"{name}는 유한한 숫자여야 합니다. (입력: {v!r})")
    return float(ox), float(oy)


def point_to_screen(x: float, y: float, scale: Scale, offset: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    sx, sy = _scales(scale)
    ox, oy = _offset(offset)
    return (x - ox) * sx, (y - oy) * sy


def point_to_original(x: float, y: float, scale: Scale, offset: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    sx, sy = _scales(scale)
    ox, oy = _offset(offset)
    return x / sx + ox, y / sy + oy


def box_to_screen(box: Box, scale: Scale, offset: tuple[float, float] = (0.0, 0.0)) -> Box:
    """원본 좌표의 박스를 화면 좌표로 바꾼다(그릴 때). 결과 x·y는 음수일 수 있다(화면 밖)."""
    sx, sy = _scales(scale)
    x, y = point_to_screen(box.x, box.y, scale, offset)
    return Box(x, y, box.width * sx, box.height * sy)


def box_to_original(box: Box, scale: Scale, offset: tuple[float, float] = (0.0, 0.0)) -> Box:
    """화면 좌표의 박스를 원본 좌표로 바꾼다(저장할 때). 저장 전에 validate_box로 영상 범위를 검사한다."""
    sx, sy = _scales(scale)
    x, y = point_to_original(box.x, box.y, scale, offset)
    return Box(x, y, box.width / sx, box.height / sy)
