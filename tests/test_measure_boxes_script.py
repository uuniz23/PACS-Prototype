"""scripts/measure_boxes.py 테스트: 합성 DICOM과 라벨 CSV로 mm 변환과 출력 파일을 확인한다."""

import io
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import measure_boxes  # noqa: E402

from tests.conftest import build_dataset  # noqa: E402


def write_dcm(path, spacing, rows=400, cols=500):
    buf = io.BytesIO()
    build_dataset(np.zeros((rows, cols), dtype=np.uint16), PixelSpacing=spacing).save_as(buf, enforce_file_format=True)
    path.write_bytes(buf.getvalue())


@pytest.fixture
def data(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    write_dcm(images / "aaaaaaaa-1.dcm", [0.5, 0.5])
    write_dcm(images / "bbbbbbbb-2.dcm", [0.25, 0.25])
    write_dcm(images / "cccccccc-3.dcm", None)  # PixelSpacing 없음
    write_dcm(images / "dddddddd-4.dcm", [0.5, 0.5])  # 음성
    labels = tmp_path / "labels.csv"
    labels.write_text(
        "patientId,x,y,width,height,Target\n"
        "aaaaaaaa-1,10,20,100,50,1\n"
        "bbbbbbbb-2,10,20,100,50,1\n"
        "cccccccc-3,10,20,100,50,1\n"
        "dddddddd-4,,,,,0\n"
        "eeeeeeee-5,10,20,100,50,1\n",  # DICOM 없음
        encoding="utf-8",
    )
    return labels, images


def test_같은_픽셀_박스도_영상의_PixelSpacing대로_mm가_다르다(data):
    rows, log = measure_boxes.collect(*data, n=10)
    by = {r.patient: r for r in rows}
    assert by["aaaaaaaa"].width_mm == pytest.approx(50.0) and by["aaaaaaaa"].height_mm == pytest.approx(25.0)
    assert by["aaaaaaaa"].area_mm2 == pytest.approx(1250.0)
    assert by["bbbbbbbb"].area_mm2 == pytest.approx(312.5)  # 같은 픽셀 크기, 간격이 절반 → 넓이 1/4
    assert by["aaaaaaaa"].area_px == by["bbbbbbbb"].area_px == 5000


def test_선택_기록과_제외_사유를_센다(data):
    rows, log = measure_boxes.collect(*data, n=10)
    assert log["positive_in_labels"] == 4 and log["positive_with_dicom"] == 3
    assert log["chosen"] == 3 and log["skipped_no_spacing"] == 1 and log["images_used"] == 2
    assert len(rows) == 2 and "cccccccc" not in {r.patient for r in rows}
    assert log["scan_count"] == 3 and (log["scan_min"], log["scan_max"]) == (0.25, 0.5)  # 음성 영상도 참고로 센다


def test_n은_환자_ID_순서로_앞에서부터_자른다(data):
    rows, log = measure_boxes.collect(*data, n=1)
    assert {r.patient for r in rows} == {"aaaaaaaa"} and log["chosen"] == 1


def test_main이_표_그림_CSV를_저장한다(data, tmp_path, monkeypatch):
    labels, images = data
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["x", "--labels", str(labels), "--images", str(images), "--out", str(out)])
    assert measure_boxes.main() == 0
    assert (out / "boxes_mm.png").stat().st_size > 1000
    assert len((out / "boxes_mm.csv").read_text(encoding="utf-8").splitlines()) == 3  # 머리글 + 박스 2개
    text = (out / "summary.md").read_text(encoding="utf-8")
    assert "어떤 영상을 어떻게 골랐나" in text and "PixelSpacing 없음 1장" in text and str(tmp_path) not in text


def test_영상이_없으면_실패한다(tmp_path, monkeypatch):
    labels = tmp_path / "l.csv"
    labels.write_text("patientId,x,y,width,height,Target\na,1,1,5,5,1\n", encoding="utf-8")
    (tmp_path / "img").mkdir()
    monkeypatch.setattr(sys, "argv", ["x", "--labels", str(labels), "--images", str(tmp_path / "img"), "--out", str(tmp_path / "o")])
    assert measure_boxes.main() == 1
