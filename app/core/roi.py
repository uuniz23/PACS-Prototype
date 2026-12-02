"""ROI(관심 영역) 통계. 순수 함수만 둔다.

streamlit, firebase_admin을 import하지 않는다.

좌표 기준 (박스 좌표와 동일, Task 06과 합의한 기준)
    원본 영상의 픽셀 좌표. 원점은 왼쪽 위, x는 가로(열), y는 세로(행).
    영역 = (x, y, width, height): 왼쪽 위 모서리 (x, y)와 크기.
    영역이 덮는 픽셀은 x <= 열 < x+width, y <= 행 < y+height.
    numpy 배열은 (행, 열) = (높이, 너비)이므로 image[y:y+height, x:x+width]로 읽는다.
    (x, y 순서와 배열 인덱스 순서가 반대이니 주의)
    영상 밖으로 나간 영역은 기본적으로 거부한다. clip=True면 영상 안쪽만 잘라 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


class RoiError(ValueError):
    """잘못된 영상 또는 ROI 영역."""


@dataclass(frozen=True)
class RoiStats:
    mean: float
    std: float  # 모표준편차(ddof=0)
    min: float
    max: float
    area: int  # 픽셀 수


def roi_stats(
    image: np.ndarray,
    x: int,
    y: int,
    width: int,
    height: int,
    *,
    clip: bool = False,
) -> RoiStats:
    """영역 안 픽셀의 통계를 계산한다. 영상은 바뀌지 않는다.

    입력:
        image   2차원 숫자 배열 (높이, 너비). bool 제외 정수·실수 dtype
        x, y    영역 왼쪽 위 모서리의 픽셀 좌표 (x=가로, y=세로, 원점=왼쪽 위)
        width   영역 가로 길이(픽셀), height 세로 길이(픽셀)
        clip    True면 영상 밖으로 나간 부분을 잘라내고 계산, False(기본)면 오류
    반환: RoiStats(mean, std, min, max, area). std는 모표준편차(ddof=0),
          area는 실제 계산에 쓰인 픽셀 수(clip 후 기준).
    오류: RoiError
        - image가 비었거나 2차원이 아니거나 숫자 배열이 아님
        - 좌표·크기가 정수가 아님
        - width 또는 height가 0 이하 (clip=True여도 오류)
        - clip=False인데 영역이 영상 밖으로 나감
        - clip=True인데 잘라낸 뒤 영역이 비어 있음 (영상과 전혀 겹치지 않음)
    """
    if not isinstance(image, np.ndarray) or image.ndim != 2 or image.size == 0:
        raise RoiError("영상은 비어 있지 않은 2차원 numpy 배열이어야 합니다.")
    if image.dtype.kind not in "iuf":
        raise RoiError(f"영상은 정수 또는 실수 배열이어야 합니다. (입력: {image.dtype})")
    for name, v in (("x", x), ("y", y), ("width", width), ("height", height)):
        if isinstance(v, bool) or not isinstance(v, (int, np.integer)):
            raise RoiError(f"{name}는 정수여야 합니다. (입력: {v!r})")
    if width <= 0 or height <= 0:
        raise RoiError(f"영역 크기는 0보다 커야 합니다. (width={width}, height={height})")

    img_h, img_w = image.shape  # 배열은 (행, 열) = (높이, 너비)
    x0, y0, x1, y1 = int(x), int(y), int(x) + int(width), int(y) + int(height)
    if clip:
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, img_w), min(y1, img_h)
        if x0 >= x1 or y0 >= y1:
            raise RoiError("영역이 영상과 겹치지 않습니다.")
    elif x0 < 0 or y0 < 0 or x1 > img_w or y1 > img_h:
        raise RoiError(
            f"영역이 영상 밖으로 나갑니다. (영역 x={x0}..{x1}, y={y0}..{y1}, "
            f"영상 가로={img_w}, 세로={img_h})"
        )

    region = image[y0:y1, x0:x1].astype(np.float64)  # 복사본
    return RoiStats(
        mean=float(region.mean()),
        std=float(region.std()),
        min=float(region.min()),
        max=float(region.max()),
        area=int(region.size),
    )
