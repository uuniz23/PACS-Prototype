"""흉부 X-ray 폐렴 의심 점수 계산 (공개 사전학습 모델, 직접 학습하지 않음).

모델: TorchXRayVision DenseNet121, 가중치 `densenet121-res224-rsna` (RSNA Pneumonia Challenge로 학습).
출처: https://github.com/mlmed/torchxrayvision (Apache-2.0)

    from app.ai.classifier import load_model, predict_score
    model = load_model()                    # 처음 한 번 (가중치는 처음 실행할 때 내려받는다)
    score = predict_score(model, image)     # image: app.core.dicom.load_dicom(...)의 결과, 0~1

- torch와 torchxrayvision은 **함수 안에서** 불러온다. 패키지가 없으면 AIUnavailableError를 낸다.
  그래서 이 파일을 import해도 torch 없이 앱과 테스트가 돈다.
- 전처리(`preprocess`)는 numpy와 OpenCV만 쓴다. torch 없이 테스트할 수 있다.
- 판정(의심/정상/보류)과 지표는 `app/core/classification.py`가 한다.

전처리는 TorchXRayVision README의 예제를 따른다.
    img = xrv.datasets.normalize(img, maxval)   # [0, maxval] → [-1024, 1024]
    img = img[None, ...]                         # 채널 1개
    XRayCenterCrop() → XRayResizer(224)          # 가운데를 정사각형으로 자르고 224×224로 줄임
여기서는 같은 계산을 numpy·OpenCV로 직접 한다(torchvision 변환 API에 기대지 않기 위해).

로컬에서 확인한 것 (2026-12-12, Windows · Python 3.14)
- RSNA 가중치의 `model.pathologies`는 ["Pneumonia", "Lung Opacity"]이다. 폐렴 점수로 "Pneumonia"를 쓴다.
- 출력은 0~1 확률로 나온다. RSNA 영상 99장(양성 49, 음성 50)의 점수가 0.007~0.998에 고르게 퍼졌다.
  보정값(op_threshs)이 없는 가중치를 쓸 때를 위해 `_to_probability`의 sigmoid 처리는 남겨 둔다.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

if TYPE_CHECKING:  # 실행할 때는 불러오지 않는다(pydicom 없이도 이 파일을 쓸 수 있게)
    from app.core.dicom import DicomImage

MODEL_NAME = "TorchXRayVision DenseNet121"
WEIGHTS = "densenet121-res224-rsna"
COMPARE_WEIGHTS = "densenet121-res224-all"  # 평가 때 비교용(RSNA 데이터 중복 영향 확인)
TARGET_LABEL = "Pneumonia"  # model.pathologies에서 읽을 항목
INPUT_SIZE = 224
XRV_RANGE = 1024.0  # TorchXRayVision 입력 범위 [-1024, 1024]

# 전처리 1단계에서 밝기 범위를 맞춘 방식 (scaling_mode)
FIXED = "fixed"  # 0 ~ 2^BitsStored-1 고정 범위. 같은 장비의 영상끼리 같은 기준이다
MINMAX = "minmax"  # 영상별 최솟값~최댓값. 영상 내용에 따라 점수가 달라질 수 있어 기록해 둔다


class AIError(Exception):
    """AI 추론 오류의 공통 부모. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class AIUnavailableError(AIError):
    """torch / torchxrayvision이 설치되지 않았거나 가중치를 불러오지 못했다."""


class AIInputError(AIError):
    """모델에 넣을 수 없는 영상(빈 영상, 2차원이 아님, 값이 모두 같음 등)."""


# ---------------------------------------------------------------- 전처리 (torch 없음)


def scaling_mode(pixels: np.ndarray, bits_stored: int | None) -> str:
    """전처리에서 밝기 범위를 어떻게 맞출지: FIXED(BitsStored 범위 안) 또는 MINMAX(그 밖, rescale로 음수 등)."""
    arr = np.asarray(pixels)
    if arr.size == 0:
        return MINMAX
    lo, hi = float(arr.min()), float(arr.max())
    if bits_stored and bits_stored > 0 and lo >= 0 and hi <= 2**bits_stored - 1:
        return FIXED
    return MINMAX


def preprocess(pixels: np.ndarray, *, bits_stored: int | None = None, monochrome1: bool = False) -> np.ndarray:
    """픽셀 배열을 모델 입력 (1, 224, 224) float32, 값 범위 [-1024, 1024]로 바꾼다.

    1. 값 범위 [0, maxval]로 맞춘다. 픽셀이 0 ~ 2^bits_stored-1 안이면 그 범위를 그대로 쓰고(FIXED),
       아니면(rescale 적용으로 음수가 있는 등) 최솟값~최댓값을 0~1로 늘린다(MINMAX, `scaling_mode`).
       MINMAX는 영상 내용에 따라 점수가 흔들릴 수 있어, 추론 기록(features["input_scaling"])에 남긴다.
    2. MONOCHROME1(값이 클수록 어두움)이면 밝기를 뒤집어 MONOCHROME2처럼 만든다.
    3. [-1024, 1024]로 바꾼다 (xrv.datasets.normalize와 같은 식).
    4. 가운데를 정사각형으로 잘라 224×224로 줄인다 (XRayCenterCrop, XRayResizer와 같은 결과).
    """
    arr = np.asarray(pixels)
    if arr.ndim != 2 or arr.size == 0:
        raise AIInputError("흑백 2차원 영상만 분석할 수 있습니다.")
    arr = arr.astype(np.float32)
    if not np.isfinite(arr).all():
        raise AIInputError("영상에 숫자가 아닌 값이 있어 분석할 수 없습니다.")

    lo, hi = float(arr.min()), float(arr.max())
    if scaling_mode(arr, bits_stored) == FIXED:
        maxval = float(2**bits_stored - 1)
    else:
        if hi == lo:
            raise AIInputError("영상의 밝기가 모두 같아 분석할 수 없습니다.")
        arr = (arr - lo) / (hi - lo)
        maxval = 1.0
    if monochrome1:
        arr = maxval - arr

    arr = (2.0 * (arr / maxval) - 1.0) * XRV_RANGE

    h, w = arr.shape
    side = min(h, w)
    top, left = (h - side) // 2, (w - side) // 2
    arr = arr[top : top + side, left : left + side]
    if side != INPUT_SIZE:
        interp = cv2.INTER_AREA if side > INPUT_SIZE else cv2.INTER_LINEAR
        arr = cv2.resize(arr, (INPUT_SIZE, INPUT_SIZE), interpolation=interp)
    return arr[None, ...].astype(np.float32)


def preprocess_dicom(image: "DicomImage") -> np.ndarray:
    """load_dicom()의 결과를 모델 입력으로 바꾼다."""
    return preprocess(image.pixels, bits_stored=image.meta.bits_stored, monochrome1=image.meta.is_monochrome1)


# ---------------------------------------------------------------- 모델 (torch 사용)


def _import_ai() -> tuple[Any, Any]:
    try:
        import torch
        import torchxrayvision as xrv
    except ImportError as exc:
        raise AIUnavailableError(
            "AI 패키지가 설치되지 않았습니다. README의 'AI 모델 설치'를 따라 requirements-ai.txt를 설치해 주세요."
        ) from exc
    return torch, xrv


def load_model(weights: str = WEIGHTS) -> Any:
    """모델을 불러온다. 가중치는 처음 실행할 때 내려받는다(~/.torchxrayvision/).

    화면에서는 st.cache_resource로 한 번만 부른다.
    """
    torch, xrv = _import_ai()
    try:
        model = xrv.models.DenseNet(weights=weights)
    except Exception as exc:  # 내려받기 실패, 잘못된 가중치 이름 등
        raise AIUnavailableError(f"AI 모델 가중치({weights})를 불러오지 못했습니다: {exc}") from exc
    model.eval()
    if TARGET_LABEL not in list(model.pathologies):
        names = [p for p in model.pathologies if p]
        raise AIUnavailableError(f"모델 출력에 '{TARGET_LABEL}' 항목이 없습니다. 출력 항목: {names}")
    return model


def _to_probability(value: float, model: Any) -> float:
    """모델 출력 하나를 0~1 확률로 바꾼다.

    TorchXRayVision은 보정값(op_threshs)이 있는 가중치면 출력을 0~1로 바꿔 돌려주고,
    없으면 sigmoid를 씌우지 않은 값을 돌려준다(apply_sigmoid가 꺼진 기본 설정).
    """
    already = getattr(model, "op_threshs", None) is not None or getattr(model, "apply_sigmoid", False)
    if already:
        return float(min(max(value, 0.0), 1.0))
    return 1.0 / (1.0 + math.exp(-value))


def predict_from_input(model: Any, model_input: np.ndarray) -> float:
    """전처리된 입력 (1, 224, 224)으로 폐렴 점수(0~1)를 계산한다."""
    torch, _ = _import_ai()
    if model_input.shape != (1, INPUT_SIZE, INPUT_SIZE):
        raise AIInputError(f"모델 입력 모양이 잘못되었습니다: {model_input.shape}")
    with torch.no_grad():
        out = model(torch.from_numpy(model_input)[None, ...])  # (1, 1, 224, 224) → (1, 출력 수)
    index = list(model.pathologies).index(TARGET_LABEL)
    return _to_probability(float(out[0, index]), model)


def predict_score(model: Any, image: "DicomImage") -> float:
    """DICOM 영상 한 장의 폐렴 의심 점수(0~1)."""
    return predict_from_input(model, preprocess_dicom(image))
