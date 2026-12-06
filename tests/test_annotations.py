"""박스 라벨 읽기와 좌표 변환 테스트 (app/core/annotations.py)."""

import io
import math

import numpy as np
import pytest

from app.core.annotations import (
    AnnotationError,
    Box,
    box_to_original,
    box_to_screen,
    make_box,
    parse_labels,
    pixel_rect,
    point_to_original,
    point_to_screen,
    validate_box,
)

HEADER = "patientId,x,y,width,height,Target\n"

# 실제 RSNA 파일과 같은 모양: 정상 1명, 박스 1개 1명, 박스 2개 1명
SAMPLE = HEADER + (
    "p-normal,,,,,0\n"
    "p-one,264.0,152.0,213.0,379.0,1\n"
    "p-two,562.0,152.0,256.0,453.0,1\n"
    "p-two,100.0,200.0,50.0,60.0,1\n"
)


# ---------------------------------------------------------------- 라벨 파일 묶기


def test_환자별로_박스와_정답을_묶는다():
    table = parse_labels(SAMPLE.encode())
    assert table.boxes_for("p-normal") == ()
    assert table.boxes_for("p-one") == (Box(264.0, 152.0, 213.0, 379.0),)
    assert table.boxes_for("p-two") == (Box(562.0, 152.0, 256.0, 453.0), Box(100.0, 200.0, 50.0, 60.0))
    assert table.targets == {"p-normal": 0, "p-one": 1, "p-two": 1}


def test_파일에_없는_환자는_None이고_정상과_구분된다():
    table = parse_labels(SAMPLE.encode())
    assert table.target_for("p-normal") == 0
    assert table.target_for("p-missing") is None
    assert table.boxes_for("p-missing") is None


def test_집계():
    assert parse_labels(SAMPLE.encode()).counts() == {"patients": 3, "positive": 2, "negative": 1, "boxes": 3}


def test_한_줄이라도_1이면_1로_묶는다():
    # 실제 파일에는 없지만, 순서와 상관없이 1이 이기는지 확인한다.
    text = HEADER + "p,,,,,0\np,10,10,5,5,1\nq,10,10,5,5,1\nq,,,,,0\n"
    assert parse_labels(text.encode()).targets == {"p": 1, "q": 1}


def test_빈_줄과_BOM과_앞뒤_공백을_처리한다():
    text = "﻿" + HEADER + "\n p1 , 1 , 2 , 3 , 4 , 1 \n\n,,,,,\n"
    table = parse_labels(text.encode("utf-8"))
    assert table.boxes_for("p1") == (Box(1.0, 2.0, 3.0, 4.0),)
    assert table.counts()["patients"] == 1


@pytest.mark.parametrize("kind", ["bytes", "text_io", "bytes_io", "path", "str_path"])
def test_여러_입력_형태를_받는다(kind, tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text(SAMPLE, encoding="utf-8")
    source = {
        "bytes": SAMPLE.encode(),
        "text_io": io.StringIO(SAMPLE),
        "bytes_io": io.BytesIO(SAMPLE.encode()),
        "path": path,
        "str_path": str(path),
    }[kind]
    assert parse_labels(source).counts()["boxes"] == 3


def test_없는_파일은_AnnotationError(tmp_path):
    with pytest.raises(AnnotationError, match="찾을 수 없습니다"):
        parse_labels(tmp_path / "nope.csv")


def test_필요한_열이_없으면_거부():
    with pytest.raises(AnnotationError, match="Target"):
        parse_labels(b"patientId,x,y,width,height\np,1,2,3,4\n")


@pytest.mark.parametrize(
    "row,message",
    [
        (",1,2,3,4,1", "patientId"),
        ("p,1,2,3,4,2", "Target"),
        ("p,1,2,3,4,", "Target"),
        ("p,,,,,1", "Target=1인데"),
        ("p,1,2,3,4,0", "Target=0인데"),
        ("p,1,,3,4,1", "일부만"),
        ("p,a,2,3,4,1", "숫자가 아닙니다"),
        ("p,1,2,0,4,1", "0보다 커야"),
        ("p,1,2,3,-4,1", "0보다 커야"),
        ("p,-1,2,3,4,1", "0 이상"),
        ("p,inf,2,3,4,1", "유한한"),
        ("p,nan,2,3,4,1", "유한한"),
    ],
)
def test_잘못된_줄은_줄_번호와_함께_거부(row, message):
    text = HEADER + "ok,,,,,0\n" + row + "\n"
    with pytest.raises(AnnotationError, match=message) as info:
        parse_labels(text.encode())
    assert "3번째 줄" in str(info.value)


# ---------------------------------------------------------------- 박스 만들기·검증


def test_make_box():
    assert make_box(1, 2, 3, 4) == Box(1.0, 2.0, 3.0, 4.0)
    assert make_box(0, 0, 0.5, 0.5).width == 0.5


@pytest.mark.parametrize("args", [(1, 2, 0, 4), (1, 2, 3, 0), (-1, 2, 3, 4), (True, 2, 3, 4), ("1", 2, 3, 4), (1, 2, math.nan, 4)])
def test_make_box_잘못된_값은_거부(args):
    with pytest.raises(AnnotationError):
        make_box(*args)


def test_영상_안의_박스는_그대로_통과():
    box = Box(10, 20, 30, 40)
    assert validate_box(box, 100, 100) == box


def test_영상_가장자리에_딱_맞는_박스는_통과():
    assert validate_box(Box(0, 0, 100, 50), 100, 50) == Box(0, 0, 100, 50)


@pytest.mark.parametrize("box", [Box(90, 10, 20, 10), Box(10, 45, 10, 10), Box(-1, 0, 10, 10), Box(0, -0.5, 10, 10)])
def test_영상_밖으로_나가면_거부(box):
    with pytest.raises(AnnotationError, match="영상 밖"):
        validate_box(box, 100, 50)


def test_clip이면_영상_안쪽만_남긴다():
    assert validate_box(Box(90, -5, 20, 20), 100, 50, clip=True) == Box(90, 0, 10, 15)


def test_clip이어도_겹치지_않으면_거부():
    with pytest.raises(AnnotationError, match="겹치지"):
        validate_box(Box(200, 10, 5, 5), 100, 50, clip=True)


@pytest.mark.parametrize("clip", [False, True])
@pytest.mark.parametrize("box", [Box(10, 10, 0, 5), Box(10, 10, 5, -1)])
def test_크기가_0_이하인_박스는_clip이어도_거부(box, clip):
    with pytest.raises(AnnotationError, match="0보다 커야"):
        validate_box(box, 100, 100, clip=clip)


@pytest.mark.parametrize("w,h", [(0, 10), (10, -1), (10.0, 10), (True, 10)])
def test_영상_크기가_잘못되면_거부(w, h):
    with pytest.raises(AnnotationError):
        validate_box(Box(0, 0, 1, 1), w, h)


def test_pixel_rect는_걸치는_픽셀을_모두_덮는다():
    assert pixel_rect(Box(1.2, 2.7, 3.0, 1.0)) == (1, 2, 4, 2)  # 열 1~4, 행 2~3
    assert pixel_rect(Box(1, 2, 3, 4)) == (1, 2, 3, 4)


def test_x는_열이고_y는_행이다():
    # 세로 50 × 가로 100 영상. 박스 (x=60, y=10, width=20, height=5)의 픽셀만 1로 칠한다.
    image = np.zeros((50, 100), dtype=np.uint8)
    x, y, w, h = pixel_rect(Box(60, 10, 20, 5))
    image[y : y + h, x : x + w] = 1
    rows, cols = np.nonzero(image)
    assert (rows.min(), rows.max()) == (10, 14)  # 세로 = y
    assert (cols.min(), cols.max()) == (60, 79)  # 가로 = x
    assert image.shape == (50, 100)  # (행, 열) = (세로, 가로)


# ---------------------------------------------------------------- 화면 좌표 ↔ 원본 좌표


def test_알려진_값으로_변환():
    assert box_to_screen(Box(100, 200, 50, 40), 0.5) == Box(50, 100, 25, 20)
    assert box_to_screen(Box(100, 200, 50, 40), 2.0, offset=(80, 150)) == Box(40, 100, 100, 80)
    assert box_to_original(Box(50, 100, 25, 20), 0.5) == Box(100, 200, 50, 40)
    assert point_to_screen(10, 20, (2.0, 3.0)) == (20, 60)
    assert point_to_original(20, 60, (2.0, 3.0)) == (10, 20)


@pytest.mark.parametrize("scale", [0.25, 0.5, 0.6835, 1.0, 1.5, 2.0, 3.7, (0.5, 0.75)])
@pytest.mark.parametrize("offset", [(0.0, 0.0), (120.0, 37.5)])
def test_왕복_변환하면_원래_박스로_돌아온다(scale, offset):
    original = Box(264.0, 152.0, 213.0, 379.0)
    back = box_to_original(box_to_screen(original, scale, offset), scale, offset)
    for a, b in zip((back.x, back.y, back.width, back.height), (original.x, original.y, original.width, original.height)):
        assert a == pytest.approx(b, abs=1e-9)


def test_화면에서_그린_박스를_저장해도_같은_위치를_가리킨다():
    # 1024×1024 영상을 512 크기로 줄여 보여 줄 때, 화면에서 그린 박스를 원본으로 바꾸면 2배가 된다.
    drawn = Box(132.0, 76.0, 106.5, 189.5)
    saved = validate_box(box_to_original(drawn, 0.5), 1024, 1024)
    assert saved == Box(264.0, 152.0, 213.0, 379.0)
    # 다른 배율(확대)로 다시 그려도 같은 원본 박스에서 출발한다.
    assert box_to_original(box_to_screen(saved, 1.25), 1.25) == saved


@pytest.mark.parametrize("scale", [0, -1, math.inf, math.nan, True, (1.0, 0.0)])
def test_배율이_잘못되면_거부(scale):
    with pytest.raises(AnnotationError):
        box_to_screen(Box(0, 0, 1, 1), scale)


def test_offset이_잘못되면_거부():
    with pytest.raises(AnnotationError):
        box_to_original(Box(0, 0, 1, 1), 1.0, offset=(math.nan, 0))
