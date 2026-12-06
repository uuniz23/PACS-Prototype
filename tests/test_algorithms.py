import numpy as np
import pytest

from app.core.algorithms import AlgorithmError, clahe, median_filter, otsu_threshold


def _noisy():
    img = np.full((9, 9), 100, dtype=np.uint8)
    img[4, 4] = 255  # salt
    img[2, 6] = 0  # pepper
    return img


def test_median_removes_noise_and_keeps_input():
    img = _noisy()
    before = img.copy()
    out = median_filter(img, kernel_size=3)
    assert (out == 100).all()
    assert out.dtype == np.uint8 and out.shape == img.shape
    assert np.array_equal(img, before)


@pytest.mark.parametrize("k", [0, -3, 2, 4, 3.0, "3", True])
def test_median_rejects_bad_kernel(k):
    with pytest.raises(AlgorithmError):
        median_filter(_noisy(), kernel_size=k)


def test_median_kernel_1_is_copy():
    img = _noisy()
    out = median_filter(img, 1)
    assert np.array_equal(out, img) and out is not img


def test_clahe_increases_contrast_and_keeps_input():
    rng = np.random.default_rng(0)
    img = rng.integers(100, 120, size=(64, 64)).astype(np.uint8)  # 낮은 대비
    before = img.copy()
    out = clahe(img, clip_limit=2.0, tile_grid_size=4)
    assert out.dtype == np.uint8 and out.shape == img.shape
    assert out.std() > img.std()
    assert np.array_equal(img, before)


@pytest.mark.parametrize("kw", [{"clip_limit": 0}, {"clip_limit": -1}, {"clip_limit": float("nan")},
                                {"tile_grid_size": 0}, {"tile_grid_size": 100}, {"tile_grid_size": 2.5}])
def test_clahe_rejects_bad_params(kw):
    with pytest.raises(AlgorithmError):
        clahe(np.zeros((32, 32), np.uint8), **kw)


def test_otsu_two_values():
    img = np.full((10, 10), 50, dtype=np.uint8)
    img[:, 5:] = 200
    before = img.copy()
    binary, t = otsu_threshold(img)
    assert 50 <= t < 200
    assert set(np.unique(binary)) == {0, 255}
    assert (binary[:, 5:] == 255).all() and (binary[:, :5] == 0).all()
    assert np.array_equal(img, before)


def test_otsu_constant_image():
    binary, t = otsu_threshold(np.full((5, 5), 77, dtype=np.uint8))
    assert t == 77 and (binary == 0).all() and binary.dtype == np.uint8


@pytest.mark.parametrize("fn", [median_filter, clahe, otsu_threshold])
@pytest.mark.parametrize("bad", [np.zeros((4, 4), np.uint16), np.zeros(4, np.uint8),
                                 np.zeros((0, 4), np.uint8), [[1, 2]]])
def test_rejects_bad_image(fn, bad):
    with pytest.raises(AlgorithmError):
        fn(bad)
