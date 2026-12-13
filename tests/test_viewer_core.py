"""뷰어·run_key·ROI 순수 함수 테스트."""

import numpy as np
import pytest

from app.core.annotations import Box, box_to_original, box_to_screen
from app.core.roi import RoiError, roi_stats
from app.core.run_key import RunKeyError, make_run_key, result_file_name
from app.core.viewer import (
    click_to_original,
    draw_corner_text,
    measure_click,
    overlay_boxes,
    rect_from_drag,
    roi_from_rect,
    roi_to_dict,
    stats_to_dict,
    view_window,
    zoom_image,
)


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


# ---------------------------------------------------------------- 영상 클릭 → 원본 좌표, 두 번 클릭 측정


def _click(x, y, width=900, height=900):
    return {"x": x, "y": y, "width": width, "height": height, "unix_time": 1}


def test_배율_1이면_화면_좌표를_배율로_나눈다():
    w = view_window(1024, 1024, 1.0)  # 900px로 그림 → scale 900/1024
    assert click_to_original(_click(450, 900), w, 900, 900, 1024, 1024) == (512.0, 1024.0)


def test_칸이_좁아_줄어들어_보여도_원본_좌표는_같다():
    w = view_window(1024, 1024, 1.0)
    # 그린 영상은 900px인데 화면에는 600px로 보인 경우: 같은 지점이 600/900 자리에 찍힌다
    assert click_to_original(_click(300, 600, width=600, height=600), w, 900, 900, 1024, 1024) == (512.0, 1024.0)


def test_확대해서_일부만_볼_때는_보이는_영역의_시작점을_더한다():
    w = view_window(1024, 1024, 2.0, 1.0, 1.0)  # 오른쪽 아래 1/4 (512~1024)
    assert (w.x0, w.y0, w.width) == (512, 512, 512)
    assert click_to_original(_click(0, 0), w, 900, 900, 1024, 1024) == (512.0, 512.0)
    assert click_to_original(_click(450, 450), w, 900, 900, 1024, 1024) == (768.0, 768.0)


def test_영상_밖_좌표는_가장자리로_맞춘다():
    w = view_window(48, 64, 1.0)
    assert click_to_original(_click(-30, 5000, 900, 1200), w, 900, 1200, 48, 64) == (0.0, 64.0)


@pytest.mark.parametrize(
    "value",
    [None, {}, {"x1": 1, "y1": 2, "width": 9, "height": 9}, _click(1, 2, width=0), _click("a", 1),
     _click(float("nan"), 1)],
)
def test_클릭_값이_없거나_이상하면_None(value):
    assert click_to_original(value, view_window(48, 64, 1.0), 900, 1200, 48, 64) is None


def test_거리는_두_번_클릭하면_좌표가_생기고_처음으로_돌아간다():
    first, coords = measure_click("distance", None, (10.0, 20.0))
    assert first == (10.0, 20.0) and coords is None
    first, coords = measure_click("distance", first, (30.0, 5.0))
    assert first is None and coords == {"x1": 10.0, "y1": 20.0, "x2": 30.0, "y2": 5.0}


def test_넓이는_두_점을_대각선으로_하는_사각형이다():
    first, _ = measure_click("area", None, (30.0, 40.0))
    assert measure_click("area", first, (10.0, 5.0)) == (None, {"x": 10.0, "y": 5.0, "width": 20.0, "height": 35.0})


def test_사각형은_어느_방향으로_찍어도_왼쪽_위가_시작이다():
    assert rect_from_drag(30, 40, 10, 5) == Box(10, 5, 20, 35)


def test_ROI는_걸친_픽셀을_모두_포함하고_영상_안으로_맞춘다():
    assert roi_from_rect(Box(1.4, 2.6, 3.0, 1.0), 48, 64) == {"x": 1, "y": 2, "width": 4, "height": 2}
    assert roi_from_rect(Box(40.5, 60.2, 20, 20), 48, 64) == {"x": 40, "y": 60, "width": 8, "height": 4}
    assert roi_from_rect(Box(5, 5, 0, 3), 48, 64) is None


# ---------------------------------------------------------------- 모서리 정보 글자


def test_모서리_글자는_네_모서리에만_그리고_입력은_그대로다():
    rgb = np.full((600, 600, 3), 128, dtype=np.uint8)
    out = draw_corner_text(rgb, {"tl": ["CR CHEST AP"], "tr": ["W 400 L 40"], "bl": ["Zoom 1.00x"], "br": ["0.14 mm"]})
    assert out.shape == rgb.shape and (rgb == 128).all()
    changed = (out != 128).any(axis=2)
    h, w = changed.shape
    for ys, xs in ((slice(0, h // 4), slice(0, w // 2)), (slice(0, h // 4), slice(w // 2, w)),
                   (slice(3 * h // 4, h), slice(0, w // 2)), (slice(3 * h // 4, h), slice(w // 2, w))):
        assert changed[ys, xs].any()
    assert not changed[h // 3: 2 * h // 3, :].any()  # 가운데(영상 내용)는 건드리지 않는다


def test_한글은_물음표로_바꾸고_작은_영상도_오류없이_그린다():
    out = draw_corner_text(np.zeros((40, 30, 3), dtype=np.uint8), {"tl": ["검사 AP", ""], "br": []})
    assert out.shape == (40, 30, 3)


def test_모서리_이름이_잘못되면_오류():
    with pytest.raises(ValueError):
        draw_corner_text(np.zeros((10, 10, 3), dtype=np.uint8), {"top": ["x"]})
