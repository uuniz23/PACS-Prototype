"""AI 모델 호출 테스트 (app/ai/classifier.py).

- 전처리와 "패키지 없음" 오류는 torch 없이 시험한다(CI에서도 돈다).
- 실제 모델 시험은 torchxrayvision이 설치된 PC에서만 돈다(CI에서는 건너뜀).
"""

import builtins

import numpy as np
import pytest

from app.ai import classifier
from app.ai.classifier import (
    INPUT_SIZE,
    TARGET_LABEL,
    XRV_RANGE,
    AIInputError,
    AIUnavailableError,
    _to_probability,
    preprocess,
)


# ---------------------------------------------------------------- 전처리


def test_출력_모양과_범위():
    pixels = np.arange(512 * 400, dtype=np.float32).reshape(512, 400) % 256
    out = preprocess(pixels, bits_stored=8)
    assert out.shape == (1, INPUT_SIZE, INPUT_SIZE)
    assert out.dtype == np.float32
    assert out.min() >= -XRV_RANGE and out.max() <= XRV_RANGE


def test_8비트_값은_0이_최소_255가_최대로_바뀐다():
    pixels = np.zeros((224, 224), dtype=np.uint8)
    pixels[:, 112:] = 255
    out = preprocess(pixels, bits_stored=8)[0]
    assert out[0, 0] == pytest.approx(-XRV_RANGE)
    assert out[0, -1] == pytest.approx(XRV_RANGE)


def test_MONOCHROME1은_밝기를_뒤집는다():
    pixels = np.zeros((224, 224), dtype=np.uint8)
    pixels[:, 112:] = 255
    normal = preprocess(pixels, bits_stored=8)
    inverted = preprocess(pixels, bits_stored=8, monochrome1=True)
    np.testing.assert_allclose(inverted, -normal)


def test_가로가_긴_영상은_가운데를_정사각형으로_자른다():
    # 세로 224, 가로 448. 가운데 224열만 밝게 → 자른 결과 전체가 밝아야 한다.
    pixels = np.zeros((224, 448), dtype=np.uint8)
    pixels[:, 112:336] = 255
    out = preprocess(pixels, bits_stored=8)[0]
    assert out.min() == pytest.approx(XRV_RANGE)


def test_범위를_벗어난_값은_최솟값_최댓값으로_늘린다():
    pixels = np.array([[-100.0, 0.0], [50.0, 100.0]], dtype=np.float32)
    out = preprocess(pixels, bits_stored=8)
    assert out.min() == pytest.approx(-XRV_RANGE, abs=1.0)
    assert out.max() == pytest.approx(XRV_RANGE, abs=1.0)


@pytest.mark.parametrize(
    "pixels",
    [
        np.zeros((0, 0)),
        np.zeros((3, 3, 3)),
        np.full((10, 10), 7.0),  # 값이 모두 같고 bits_stored도 없음
        np.array([[np.nan, 1.0], [2.0, 3.0]]),
    ],
)
def test_분석할_수_없는_영상은_거부(pixels):
    with pytest.raises(AIInputError):
        preprocess(pixels)


# ---------------------------------------------------------------- 출력 → 확률


class _Model:
    def __init__(self, op_threshs=None, apply_sigmoid=False):
        self.op_threshs = op_threshs
        self.apply_sigmoid = apply_sigmoid


def test_보정값이_없으면_sigmoid를_씌운다():
    assert _to_probability(0.0, _Model()) == pytest.approx(0.5)
    assert _to_probability(10.0, _Model()) == pytest.approx(1.0, abs=1e-4)


def test_보정값이_있으면_그대로_쓴다():
    assert _to_probability(0.73, _Model(op_threshs=[0.5])) == pytest.approx(0.73)
    assert _to_probability(0.73, _Model(apply_sigmoid=True)) == pytest.approx(0.73)


# ---------------------------------------------------------------- 패키지 없음


def test_AI_패키지가_없으면_분명한_오류(monkeypatch):
    # 이 테스트 파일이 torch 없이 import된 것 자체가 "파일은 torch 없이 불러와진다"는 확인이다(CI).
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.split(".")[0] in ("torch", "torchxrayvision"):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(AIUnavailableError, match="AI 패키지가 설치되지 않았습니다"):
        classifier.load_model()
    with pytest.raises(AIUnavailableError):
        classifier.predict_from_input(object(), np.zeros((1, INPUT_SIZE, INPUT_SIZE), dtype=np.float32))


# ---------------------------------------------------------------- 실제 모델 (설치된 PC에서만)


@pytest.fixture(scope="module")
def real_model():
    pytest.importorskip("torchxrayvision")
    try:
        return classifier.load_model()
    except AIUnavailableError as err:  # 가중치를 내려받지 못한 경우 등
        pytest.skip(err.message)


def test_실제_모델은_폐렴_항목을_가진다(real_model):
    assert TARGET_LABEL in list(real_model.pathologies)


def test_실제_모델로_점수를_계산한다(real_model):
    rng = np.random.default_rng(0)
    pixels = rng.integers(0, 256, size=(512, 512)).astype(np.float32)
    score = classifier.predict_from_input(real_model, preprocess(pixels, bits_stored=8))
    assert 0.0 <= score <= 1.0
