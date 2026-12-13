"""등록 영상 자동 점검 규칙 (app/core/image_check.py)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.core.dicom import DicomMeta
from app.core.image_check import (
    DUPLICATE,
    NO_SPACING,
    NOT_CHEST,
    NOT_XRAY,
    VIEW_MISMATCH,
    VIEW_MISSING,
    check_dicom,
    describe,
    ordered,
)

OK = DicomMeta(
    rows=64, columns=48, photometric_interpretation="MONOCHROME2", bits_stored=12, rescale_slope=1.0,
    rescale_intercept=0.0, window_center=None, window_width=None, pixel_spacing=(0.14, 0.14), modality="CR",
    body_part="CHEST", view_position="PA",
)


def test_정상_영상은_문제가_없다():
    assert check_dicom(OK, "chest_xray_pa") == []
    assert check_dicom(replace(OK, view_position="AP", modality="DX"), "chest_xray_ap") == []


@pytest.mark.parametrize(
    ("change", "exam", "expected"),
    [
        ({"view_position": "AP"}, "chest_xray_pa", [VIEW_MISMATCH]),
        ({"view_position": " pa "}, "chest_xray_pa", []),  # 대소문자·공백은 같은 값으로 본다
        ({"view_position": None}, "chest_xray_pa", [VIEW_MISSING]),
        ({"body_part": "HAND"}, "chest_xray_pa", [NOT_CHEST]),
        ({"body_part": None}, "chest_xray_pa", []),  # 부위 정보 없음은 문제로 보지 않는다
        ({"modality": "CT"}, "chest_xray_pa", [NOT_XRAY]),
        ({"pixel_spacing": None}, "chest_xray_pa", [NO_SPACING]),
        ({"view_position": "LL", "modality": "MR", "pixel_spacing": None}, "chest_xray_ap", [VIEW_MISMATCH, NOT_XRAY, NO_SPACING]),
    ],
)
def test_문제_항목(change, exam, expected):
    assert check_dicom(replace(OK, **change), exam) == expected


def test_모르는_검사_구분이면_촬영_방향은_점검하지_않는다():
    assert check_dicom(replace(OK, view_position=None), "other") == []


def test_코드_순서와_중복_정리():
    assert ordered([DUPLICATE, NO_SPACING, "unknown", NO_SPACING, VIEW_MISMATCH]) == [VIEW_MISMATCH, NO_SPACING, DUPLICATE]


def test_화면_문장에_실제_값을_넣는다():
    text = describe(VIEW_MISMATCH, replace(OK, view_position="AP"), "chest_xray_pa")
    assert "검사 구분(PA)" in text and "촬영 방향(AP)" in text
    assert "HAND" in describe(NOT_CHEST, replace(OK, body_part="HAND"))
    assert "중복" in describe(DUPLICATE)
    assert "알 수 없는" in describe("nope")
