"""영상 처리 알고리즘 (Median, CLAHE, Otsu). 순수 함수만 둔다.

streamlit, firebase_admin을 import하지 않는다.
모든 함수는 받은 배열을 고치지 않고 새 배열을 돌려준다.
입력은 2차원 8비트(uint8) 영상이다. (windowing 결과가 uint8이므로 같은 형식으로 맞춤)

주의: 함수의 파라미터 이름(kernel_size, clip_limit, tile_grid_size)은 영상 처리
이력에 저장되므로 바꾸지 않는다. 바꾸려면 ALGORITHM_VERSION을 올리고 이력 호환을 확인한다.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

ALGORITHM_VERSION = "1"


class AlgorithmError(ValueError):
    """잘못된 영상 또는 파라미터."""


def _check_uint8_image(image: np.ndarray) -> np.ndarray:
    if not isinstance(image, np.ndarray) or image.ndim != 2 or image.size == 0:
        raise AlgorithmError("영상은 비어 있지 않은 2차원 numpy 배열이어야 합니다.")
    if image.dtype != np.uint8:
        raise AlgorithmError(f"영상은 uint8이어야 합니다. (입력: {image.dtype})")
    return image


def _check_int(value, name: str) -> int:
    # bool은 int의 하위 클래스라 따로 막는다.
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise AlgorithmError(f"{name}는 정수여야 합니다. (입력: {value!r})")
    return int(value)


def median_filter(image: np.ndarray, kernel_size: int = 3) -> np.ndarray:
    """Median 필터로 잡음(특히 salt-and-pepper)을 줄인다.

    입력:
        image        2차원 uint8 배열 (높이, 너비)
        kernel_size  정사각 커널 한 변의 길이. 3 이상의 홀수 (기본 3)
    반환: 새 uint8 배열, 값 범위 0~255, shape는 image와 같다. 가장자리는 복제 패딩.
    오류: AlgorithmError
        - image가 비었거나 2차원이 아니거나 uint8이 아님
        - kernel_size가 정수가 아니거나, 짝수이거나, 1 미만
    지원 범위: kernel_size 1은 입력 복사본을 돌려준다.
    """
    _check_uint8_image(image)
    k = _check_int(kernel_size, "kernel_size")
    if k <= 0 or k % 2 == 0:
        raise AlgorithmError(f"kernel_size는 1 이상의 홀수여야 합니다. (입력: {k})")
    if k == 1:
        return image.copy()
    return cv2.medianBlur(np.ascontiguousarray(image), k)


def clahe(
    image: np.ndarray,
    clip_limit: float = 2.0,
    tile_grid_size: int = 8,
) -> np.ndarray:
    """CLAHE(대비 제한 적응형 히스토그램 평활화)로 국소 대비를 높인다.

    입력:
        image           2차원 uint8 배열 (높이, 너비)
        clip_limit      대비 제한 값. 0보다 큰 유한 수 (기본 2.0). 클수록 대비가 강해짐
        tile_grid_size  영상을 가로·세로 각각 몇 칸으로 나눌지. 1 이상 정수 (기본 8)
                        (칸 수이며 칸의 픽셀 크기가 아니다)
    반환: 새 uint8 배열, 값 범위 0~255, shape는 image와 같다.
    오류: AlgorithmError
        - image가 비었거나 2차원이 아니거나 uint8이 아님
        - clip_limit가 숫자가 아니거나 0 이하/NaN/무한대
        - tile_grid_size가 정수가 아니거나 1 미만, 또는 영상 높이/너비보다 큼
    """
    _check_uint8_image(image)
    if isinstance(clip_limit, bool) or not isinstance(clip_limit, (int, float, np.number)):
        raise AlgorithmError(f"clip_limit는 숫자여야 합니다. (입력: {clip_limit!r})")
    clip = float(clip_limit)
    if not math.isfinite(clip) or clip <= 0:
        raise AlgorithmError(f"clip_limit는 0보다 큰 유한 수여야 합니다. (입력: {clip})")
    grid = _check_int(tile_grid_size, "tile_grid_size")
    if grid < 1 or grid > min(image.shape):
        raise AlgorithmError(
            f"tile_grid_size는 1 이상, 영상 크기{image.shape} 이하여야 합니다. (입력: {grid})"
        )
    engine = cv2.createCLAHE(clipLimit=clip, tileGridSize=(grid, grid))
    return engine.apply(np.ascontiguousarray(image))


def otsu_threshold(image: np.ndarray) -> tuple[np.ndarray, int]:
    """Otsu 방법으로 임계값을 자동으로 정해 이진 영상을 만든다.

    입력: image  2차원 uint8 배열 (높이, 너비)
    반환: (binary, threshold)
        binary     새 uint8 배열, 값은 0 또는 255만. 픽셀 > threshold 이면 255
        threshold  정수 0~255. 두 값으로 된 영상이면 낮은 값 이상 높은 값 미만이다.
    오류: AlgorithmError  image가 비었거나 2차원이 아니거나 uint8이 아님
    지원 범위: 모든 픽셀이 같은 값 v인 영상은 구분할 대상이 없으므로
        threshold = v, binary = 전부 0 으로 돌려준다. (오류 아님)
    """
    _check_uint8_image(image)
    lo, hi = int(image.min()), int(image.max())
    if lo == hi:
        return np.zeros(image.shape, dtype=np.uint8), lo
    t, binary = cv2.threshold(
        np.ascontiguousarray(image), 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU
    )
    return binary, int(t)
