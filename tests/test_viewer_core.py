"""뷰어·run_key·ROI 순수 함수 테스트."""

import numpy as np
import pytest

from app.core.annotations import Box, box_to_original, box_to_screen
from app.core.roi import RoiError, roi_stats
from app.core.run_key import RunKeyError, make_run_key, result_file_name
from app.core.viewer import overlay_boxes, roi_to_dict, stats_to_dict, zoom_image


@pytest.mark.parametrize("zoom", [0.25, 0.5, 1.0, 1.5, 2.0, 4.0])
def test_좌표_왕복_변환은_배율과_상관없이_같다(zoom):
    box = Box(264.0, 152.0, 213.0, 379.0)
    for offset in [(0.0, 0.0), (30.0, 12.5)]:
        back = box_to_original(box_to_screen(box, zoom, offset), zoom, offset)
        assert (back.x, back.y, back.width, back.height) == pytest.approx((box.x, box.y, box.width, box.height))


def test_확대해도_박스가_같은_부위에_그려진다():
    gray = np.zeros((40, 60), dtype=np.uint8)
    box = Box(10, 20, 20, 10)
    for zoom in (0.5, 1.0, 2.0):
        rgb = overlay_boxes(zoom_image(gray, zoom), [box], zoom)
        ys, xs = np.nonzero(rgb[:, :, 0] > 0)  # 노란 박스(255,200,0)의 R 채널
        # 선 두께(2px)만큼의 오차는 허용한다
        assert abs(xs.min() - 10 * zoom) <= 1 and abs(ys.min() - 20 * zoom) <= 1
        assert abs(xs.max() - 30 * zoom) <= 2 and abs(ys.max() - 30 * zoom) <= 2


def test_zoom_image는_크기만_바꾸고_원본을_건드리지_않는다():
    gray = np.arange(12, dtype=np.uint8).reshape(3, 4)
    before = gray.copy()
    assert zoom_image(gray, 2.0).shape == (6, 8)
    assert zoom_image(gray, 0.5).shape == (2, 2)
    assert np.array_equal(gray, before)
    with pytest.raises(ValueError):
        zoom_image(gray, 10)


def test_ROI_통계가_알려진_영상에서_맞다():
    img = np.arange(16, dtype=np.float32).reshape(4, 4)  # 0..15
    s = roi_stats(img, 1, 1, 2, 2)  # 5,6,9,10
    assert (s.mean, s.area, s.min, s.max) == (7.5, 4, 5, 10)
    assert s.std == pytest.approx(np.std([5, 6, 9, 10]))
    assert stats_to_dict(s)["area"] == 4
    assert roi_to_dict(1, 1, 2, 2) == {"x": 1, "y": 1, "width": 2, "height": 2}


@pytest.mark.parametrize("roi", [(0, 0, 0, 3), (3, 3, 3, 3), (-1, 0, 2, 2)])
def test_영상_밖이거나_크기_0인_ROI는_거부(roi):
    with pytest.raises(RoiError):
        roi_stats(np.zeros((4, 4)), *roi)


BASE = dict(image_id="img", algorithm="median", version="1", params={"kernel_size": 3, "window": {"level": 100, "width": 200}}, roi=None)


def test_run_key는_같은_조건에서_같다():
    k = make_run_key(**BASE)
    assert k == make_run_key(**BASE)
    assert len(k) == 64
    reordered = {"window": {"width": 200, "level": 100}, "kernel_size": 3}
    assert make_run_key(**{**BASE, "params": reordered}) == k  # 키 순서 무관
    assert make_run_key(**{**BASE, "params": {"kernel_size": 3.0, "window": {"level": 100.0, "width": 200.0}}}) == k


@pytest.mark.parametrize(
    "change",
    [
        dict(image_id="other"),
        dict(algorithm="clahe"),
        dict(version="2"),
        dict(params={"kernel_size": 5, "window": {"level": 100, "width": 200}}),
        dict(params={"kernel_size": 3, "window": {"level": 101, "width": 200}}),
        dict(roi={"x": 0, "y": 0, "width": 2, "height": 2}),
    ],
)
def test_run_key는_다른_조건에서_다르다(change):
    assert make_run_key(**{**BASE, **change}) != make_run_key(**BASE)


def test_ROI_좌표가_다르면_run_key가_다르다():
    a = make_run_key(**{**BASE, "roi": {"x": 0, "y": 0, "width": 2, "height": 2}})
    b = make_run_key(**{**BASE, "roi": {"x": 0, "y": 1, "width": 2, "height": 2}})
    assert a != b


def test_run_key는_잘못된_값을_거부():
    with pytest.raises(RunKeyError):
        make_run_key(**{**BASE, "params": {"x": float("nan")}})
    with pytest.raises(RunKeyError):
        make_run_key(**{**BASE, "image_id": ""})
    assert result_file_name("abc") == "abc.png"
