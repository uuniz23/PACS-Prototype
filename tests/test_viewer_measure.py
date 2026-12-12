"""측정 겹쳐 그리기 테스트: 확대·축소해도 같은 위치에 그려지는지, 정답 박스와 색이 다른지."""

import numpy as np
import pytest

from app.core.measure import UNIT_MM, UNIT_MM2, format_measurement
from app.core.viewer import MeasureOverlay, overlay_boxes, overlay_measurements, zoom_image
from app.core.annotations import Box

PINK = (255, 60, 220)
YELLOW = (255, 200, 0)
DIST = MeasureOverlay("distance", {"x1": 40.0, "y1": 50.0, "x2": 120.0, "y2": 50.0}, "")
AREA = MeasureOverlay("area", {"x": 40.0, "y": 30.0, "width": 80.0, "height": 40.0}, "")


def base(zoom):
    gray = np.full((100, 200), 128, np.uint8)
    return overlay_boxes(zoom_image(gray, zoom), [], zoom)


def has_color(img, color, x, y, r=2):
    patch = img[max(y - r, 0): y + r + 1, max(x - r, 0): x + r + 1]
    return bool((patch == np.array(color)).all(axis=2).any())


@pytest.mark.parametrize("zoom", [0.5, 1.0, 2.0, 4.0])
def test_거리_끝점은_배율에_따라_같은_원본_위치에_그려진다(zoom):
    out = overlay_measurements(base(zoom), [DIST], zoom)
    assert has_color(out, PINK, round(40 * zoom), round(50 * zoom))
    assert has_color(out, PINK, round(120 * zoom), round(50 * zoom))


@pytest.mark.parametrize("zoom", [0.5, 1.0, 2.0, 4.0])
def test_넓이_사각형_모서리는_배율에_따라_같은_원본_위치에_그려진다(zoom):
    out = overlay_measurements(base(zoom), [AREA], zoom)
    # 왼쪽 위 모서리에서 선이 시작한다(점선의 첫 조각).
    assert has_color(out, PINK, round(40 * zoom), round(30 * zoom), r=2)
    assert has_color(out, PINK, round(40 * zoom), round(70 * zoom) - 1, r=3)


def test_입력_영상은_바뀌지_않는다():
    img = base(2.0)
    before = img.copy()
    out = overlay_measurements(img, [DIST, AREA], 2.0)
    assert (img == before).all() and out is not img and (out != before).any()


def test_측정_색은_정답_박스_색과_다르다():
    zoom = 2.0
    gray = np.full((100, 200), 128, np.uint8)
    boxed = overlay_boxes(zoom_image(gray, zoom), [Box(40, 30, 80, 40)], zoom)
    both = overlay_measurements(boxed, [DIST], zoom)
    assert has_color(both, YELLOW, 80, 60) and has_color(both, PINK, 80, 100)
    assert PINK != YELLOW


def test_저장_전_미리보기는_다른_색이다():
    pending = MeasureOverlay("distance", DIST.coords, "", pending=True)
    out = overlay_measurements(base(1.0), [pending], 1.0)
    assert has_color(out, (80, 255, 120), 40, 50) and not has_color(out, PINK, 40, 50)


def test_영상_가장자리_밖_좌표도_오류없이_그린다():
    edge = MeasureOverlay("distance", {"x1": 0, "y1": 0, "x2": 200, "y2": 100}, "123.4 mm")
    assert overlay_measurements(base(1.0), [edge], 1.0).shape == (100, 200, 3)


def test_표시_문구():
    assert format_measurement("distance", 45.24, UNIT_MM) == "45.2 mm"
    assert format_measurement("area", 32.1 * 28.4, UNIT_MM2, 32.1, 28.4) == "32.1 × 28.4 mm (9.1 cm²)"
