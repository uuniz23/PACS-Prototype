"""보이는 영역 계산과 그리기 테스트: 확대하면 일부를 잘라 같은 너비로 그리고, 박스·측정이 같은 부위에 그려지는지."""

import numpy as np
import pytest

from app.core.annotations import Box
from app.core.viewer import DISPLAY_WIDTH, MeasureOverlay, overlay_boxes, render_view, view_window

YELLOW = (255, 200, 0)
PINK = (255, 60, 220)


def has_color(img, color, x, y, r=2):
    patch = img[max(y - r, 0) : y + r + 1, max(x - r, 0) : x + r + 1].reshape(-1, 3)
    return any(tuple(int(v) for v in p) == color for p in patch)


def test_원래_크기와_축소는_전체를_보여_주고_너비만_바뀐다():
    w = view_window(1024, 800, 1.0)
    assert (w.x0, w.y0, w.width, w.height) == (0, 0, 1024, 800) and w.scale == pytest.approx(DISPLAY_WIDTH / 1024)
    half = view_window(1024, 800, 0.5)
    assert (half.width, half.height) == (1024, 800) and half.scale == pytest.approx(DISPLAY_WIDTH * 0.5 / 1024)


def test_확대하면_가운데_일부만_보이고_그리는_너비는_같다():
    w = view_window(1024, 1024, 2.0)
    assert (w.x0, w.y0, w.width, w.height) == (256, 256, 512, 512)
    assert w.width * w.scale == pytest.approx(DISPLAY_WIDTH)


@pytest.mark.parametrize(("cx", "cy", "x0", "y0"), [(0.0, 0.0, 0, 0), (1.0, 1.0, 768, 768), (0.25, 0.75, 128, 640)])
def test_보이는_위치를_옮겨도_영상_밖으로_나가지_않는다(cx, cy, x0, y0):
    w = view_window(1024, 1024, 4.0, cx, cy)
    assert (w.x0, w.y0, w.width, w.height) == (x0, y0, 256, 256)
    assert 0 <= w.x0 <= 1024 - w.width and 0 <= w.y0 <= 1024 - w.height


@pytest.mark.parametrize(("cols", "rows", "zoom"), [(0, 10, 1.0), (10, 10, 0.1), (10, 10, 5.0)])
def test_잘못된_크기나_배율은_거부(cols, rows, zoom):
    with pytest.raises(ValueError):
        view_window(cols, rows, zoom)


def test_원본_크기와_상관없이_같은_너비로_그린다():
    for size in (512, 1024, 3000):
        gray = np.zeros((size, size), np.uint8)
        assert render_view(gray, view_window(size, size, 1.0)).shape[1] == DISPLAY_WIDTH


def test_확대해도_박스가_같은_원본_부위에_그려진다():
    gray = np.zeros((1000, 1000), np.uint8)
    box = Box(500, 500, 100, 100)  # 가운데 박스
    for zoom in (1.0, 2.0, 4.0):
        w = view_window(1000, 1000, zoom)
        rgb = render_view(gray, w, [box])
        sx, sy = round((500 - w.x0) * w.scale), round((500 - w.y0) * w.scale)
        assert has_color(rgb, YELLOW, sx, sy), zoom


def test_보이는_영역_밖의_박스는_그려지지_않는다():
    gray = np.zeros((1000, 1000), np.uint8)
    w = view_window(1000, 1000, 4.0, 1.0, 1.0)  # 오른쪽 아래만 보임
    rgb = render_view(gray, w, [Box(10, 10, 50, 50)])
    assert not (rgb == np.array(YELLOW, np.uint8)).all(axis=2).any()


def test_측정도_잘라_낸_영역_기준으로_그린다():
    gray = np.zeros((1000, 1000), np.uint8)
    w = view_window(1000, 1000, 2.0)  # 250~750 영역
    m = MeasureOverlay("distance", {"x1": 400.0, "y1": 500.0, "x2": 600.0, "y2": 500.0}, "28.6 mm")
    rgb = render_view(gray, w, measures=[m])
    assert has_color(rgb, PINK, round((400 - 250) * w.scale), round((500 - 250) * w.scale))
    assert has_color(rgb, PINK, round((600 - 250) * w.scale), round((500 - 250) * w.scale))


def test_offset이_없으면_예전과_같게_그린다():
    gray = np.zeros((100, 100), np.uint8)
    a = overlay_boxes(gray, [Box(10, 10, 20, 20)], 1.0)
    b = overlay_boxes(gray, [Box(10, 10, 20, 20)], 1.0, offset=(0.0, 0.0))
    assert (a == b).all()


def test_처리_결과처럼_같은_크기의_다른_영상도_같은_영역을_보여_준다():
    gray = np.arange(400 * 400, dtype=np.uint32).reshape(400, 400).astype(np.uint8)
    w = view_window(400, 400, 2.0, 0.0, 0.0)
    a = render_view(gray, w)
    b = render_view(gray.copy(), w)
    assert a.shape == b.shape and (a == b).all()
