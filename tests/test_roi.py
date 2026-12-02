import numpy as np
import pytest

from app.core.roi import RoiError, roi_stats


def _img():
    # 높이 4, 너비 6. 값 = 행*10 + 열
    return (np.arange(4)[:, None] * 10 + np.arange(6)[None, :]).astype(np.int16)


def test_stats_values():
    s = roi_stats(_img(), x=1, y=2, width=3, height=2)
    region = np.array([[21, 22, 23], [31, 32, 33]], dtype=float)
    assert s.area == 6
    assert s.mean == pytest.approx(region.mean())
    assert s.std == pytest.approx(region.std())
    assert (s.min, s.max) == (21.0, 33.0)


def test_xy_is_column_row_not_swapped():
    # x는 가로(열), y는 세로(행). 너비 6, 높이 4 영상에서 x=5는 유효, y=5는 영상 밖.
    assert roi_stats(_img(), x=5, y=0, width=1, height=1).mean == 5.0
    with pytest.raises(RoiError):
        roi_stats(_img(), x=0, y=5, width=1, height=1)
    assert roi_stats(_img(), x=0, y=3, width=1, height=1).mean == 30.0


def test_full_image_and_input_unchanged():
    img = _img()
    before = img.copy()
    assert roi_stats(img, 0, 0, 6, 4).area == 24
    assert np.array_equal(img, before)


@pytest.mark.parametrize("box", [(-1, 0, 2, 2), (0, -1, 2, 2), (5, 0, 2, 2), (0, 3, 2, 2), (10, 10, 2, 2)])
def test_out_of_image_rejected(box):
    with pytest.raises(RoiError):
        roi_stats(_img(), *box)


def test_out_of_image_clipped():
    s = roi_stats(_img(), -1, -1, 3, 3, clip=True)  # 실제로는 x 0..2, y 0..2 → 2x2
    assert s.area == 4 and s.max == 11.0
    with pytest.raises(RoiError):
        roi_stats(_img(), 10, 10, 2, 2, clip=True)


@pytest.mark.parametrize("clip", [False, True])
@pytest.mark.parametrize("box", [(0, 0, 0, 2), (0, 0, 2, 0), (0, 0, -1, 2)])
def test_zero_size_rejected(box, clip):
    with pytest.raises(RoiError):
        roi_stats(_img(), *box, clip=clip)


def test_bad_types():
    with pytest.raises(RoiError):
        roi_stats(_img(), 0.5, 0, 2, 2)
    with pytest.raises(RoiError):
        roi_stats(np.zeros(5), 0, 0, 1, 1)
