"""거리·넓이 계산(app/core/measure.py) 테스트."""

import math

import pytest

from app.core.annotations import Box, box_to_original, point_to_original
from app.core.measure import (
    MeasureError,
    UNIT_MM,
    UNIT_MM2,
    UNIT_PX,
    UNIT_PX2,
    check_spacing,
    format_area,
    format_distance,
    measure_area,
    measure_distance,
    round_distance,
)

W, H = 1000, 800
SP = (0.5, 0.5)


def test_수평_거리는_열_간격을_곱한다():
    r = measure_distance((0, 10), (100, 10), SP, W, H)
    assert r.value == pytest.approx(50.0) and r.unit == UNIT_MM and r.calibrated


def test_수직_거리는_행_간격을_곱한다():
    r = measure_distance((10, 0), (10, 100), (0.2, 0.5), W, H)
    assert r.value == pytest.approx(20.0)  # 행 간격 0.2 × 100


def test_수평은_열_간격_수직은_행_간격이다():
    # PixelSpacing = (행, 열) = (0.2, 0.5)
    assert measure_distance((0, 0), (100, 0), (0.2, 0.5), W, H).value == pytest.approx(50.0)
    assert measure_distance((0, 0), (0, 100), (0.2, 0.5), W, H).value == pytest.approx(20.0)


def test_대각선_거리():
    r = measure_distance((0, 0), (300, 400), (1.0, 1.0), W, H)
    assert r.value == pytest.approx(500.0)


def test_행_열_간격이_다른_대각선():
    r = measure_distance((0, 0), (100, 100), (0.2, 0.5), W, H)
    assert r.value == pytest.approx(math.hypot(50, 20))


def test_점_순서를_바꿔도_같다():
    a = measure_distance((5, 7), (200, 300), SP, W, H).value
    b = measure_distance((200, 300), (5, 7), SP, W, H).value
    assert a == b


def test_PixelSpacing이_없으면_픽셀_단위():
    r = measure_distance((0, 0), (30, 40), None, W, H)
    assert r.value == pytest.approx(50.0) and r.unit == UNIT_PX and not r.calibrated


def test_같은_점은_거부한다():
    with pytest.raises(MeasureError):
        measure_distance((5, 5), (5, 5), SP, W, H)


@pytest.mark.parametrize("p", [(-1, 0), (0, -0.5), (W + 1, 0), (0, H + 1)])
def test_영상_밖의_점은_거부한다(p):
    with pytest.raises(MeasureError):
        measure_distance((10, 10), p, SP, W, H)
    with pytest.raises(MeasureError):
        measure_distance(p, (10, 10), SP, W, H)


def test_영상_가장자리_점은_허용한다():
    assert measure_distance((0, 0), (W, H), SP, W, H).value > 0


@pytest.mark.parametrize("p", [(float("nan"), 0), (0, float("inf")), ("1", 2), (True, 2), (1,), None])
def test_잘못된_점_값은_거부한다(p):
    with pytest.raises(MeasureError):
        measure_distance((10, 10), p, SP, W, H)


@pytest.mark.parametrize(
    "bad",
    [(0, 0.5), (0.5, 0), (-0.1, 0.5), (float("nan"), 0.5), (0.5, float("inf")), ("0.5", 0.5), (True, 0.5), (0.5,),
     (0.5, 0.5, 0.5), 0.5],
)
def test_잘못된_PixelSpacing은_거부한다(bad):
    with pytest.raises(MeasureError):
        measure_distance((0, 0), (10, 10), bad, W, H)
    with pytest.raises(MeasureError):
        measure_area(Box(0, 0, 10, 10), bad, W, H)


def test_check_spacing은_None과_정상값을_통과시킨다():
    assert check_spacing(None) is None
    assert check_spacing([0.1, 0.2]) == (0.1, 0.2)
    assert check_spacing((1, 2)) == (1.0, 2.0)


def test_넓이와_폭_높이():
    r = measure_area(Box(10, 10, 100, 50), (0.5, 0.25), W, H)
    # 폭 = 100 × 열 간격 0.25 = 25, 높이 = 50 × 행 간격 0.5 = 25
    assert r.width == pytest.approx(25.0) and r.height == pytest.approx(25.0)
    assert r.value == pytest.approx(625.0) and r.unit == UNIT_MM2 and r.length_unit == UNIT_MM and r.calibrated


def test_넓이_PixelSpacing이_없으면_픽셀():
    r = measure_area(Box(0, 0, 30, 20), None, W, H)
    assert r.value == 600 and r.unit == UNIT_PX2 and r.width == 30 and r.height == 20 and not r.calibrated


def test_영상_밖_박스는_거부한다():
    with pytest.raises(MeasureError):
        measure_area(Box(950, 0, 100, 10), SP, W, H)
    with pytest.raises(MeasureError):
        measure_area(Box(0, 0, 0, 10), SP, W, H)


def test_반올림_표시():
    assert round_distance(45.2488) == 45.2
    assert format_distance(45.2488, UNIT_MM) == "45.2 mm"
    assert format_distance(120, UNIT_PX) == "120.0 px"
    assert format_area(32.1 * 28.4, UNIT_MM2, 32.1, 28.4) == "32.1 × 28.4 mm (9.1 cm²)"
    assert format_area(3000, UNIT_PX2) == "3,000 px²"
    assert format_area(3000, UNIT_PX2, 60, 50) == "60 × 50 px (3,000 px²)"


def test_확대_배율이_달라도_같은_원본_좌표와_값이_나온다():
    # 원본 (100, 200)~(300, 200)을 배율 0.5, 1, 2, 3.7로 그렸다고 보고, 화면 좌표를 다시 원본으로 바꿔 잰다.
    values = set()
    for scale in (0.5, 1.0, 2.0, 3.7):
        s1 = (100 * scale, 200 * scale)
        s2 = (300 * scale, 200 * scale)
        p1 = point_to_original(*s1, scale)
        p2 = point_to_original(*s2, scale)
        values.add(round(measure_distance(p1, p2, SP, W, H).value, 9))
    assert values == {100.0}


def test_확대_배율이_달라도_박스_넓이가_같다():
    results = set()
    for scale in (0.5, 1.0, 2.0, 4.0):
        screen = Box(50 * scale, 60 * scale, 200 * scale, 100 * scale)
        results.add(round(measure_area(box_to_original(screen, scale), SP, W, H).value, 9))
    assert results == {200 * 0.5 * 100 * 0.5}
