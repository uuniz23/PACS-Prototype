"""측정 서비스 테스트: 서버에서 PixelSpacing을 읽어 계산, 역할별 권한, 합성 DICOM 정확도."""

import io

import numpy as np
import pytest

from app.core.annotations import point_to_original
from app.services.images import upload_image
from app.services.measurements import (
    MeasurementEditError,
    add_area,
    add_distance,
    delete_image_measurement,
    get_pixel_spacing,
    list_image_measurements,
)
from app.services.permissions import PermissionDenied
from app.services.storage import FileStorage
from tests.conftest import build_dataset
from tests.fakes.memory_repo import InMemoryRepo
from tests.test_images import ADMIN, NO_ROLE, OTHER_REVIEWER, OTHER_UPLOADER, REVIEWER, UPLOADER, case  # noqa: F401


def synthetic(spacing, rows=200, cols=300) -> bytes:
    """PixelSpacing을 정해 둔 합성 DICOM (rows × cols)."""
    pixels = np.zeros((rows, cols), dtype=np.uint16)
    buffer = io.BytesIO()
    build_dataset(pixels, PixelSpacing=spacing).save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


@pytest.fixture
def repo():
    return InMemoryRepo()


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


def make_image(repo, storage, case, data):
    return upload_image(repo, storage, ADMIN, case_id=case.case_id, filename="a.dcm", data=data).image


@pytest.fixture
def image(repo, storage, case):
    return make_image(repo, storage, case, synthetic([0.5, 0.5]))


# ---------------------------------------------------------------- 정확도 (합성 영상)


def test_합성_영상_가로_100픽셀은_50mm(repo, storage, image):
    m = add_distance(repo, storage, REVIEWER, image_id=image.image_id, x1=10, y1=20, x2=110, y2=20)
    assert m.kind == "distance" and m.unit == "mm"
    assert m.value == pytest.approx(50.0, abs=1e-9)
    assert m.pixel_spacing == (0.5, 0.5) and m.author_uid == "r1"


def test_합성_영상_대각선_3_4_5는_2_5mm_배(repo, storage, image):
    m = add_distance(repo, storage, REVIEWER, image_id=image.image_id, x1=0, y1=0, x2=60, y2=80)
    assert m.value == pytest.approx(50.0)  # 100픽셀 × 0.5


def test_합성_영상_넓이는_폭_높이_곱이다(repo, storage, image):
    m = add_area(repo, storage, REVIEWER, image_id=image.image_id, x=10, y=10, width=100, height=60)
    assert (m.width, m.height) == (pytest.approx(50.0), pytest.approx(30.0))
    assert m.value == pytest.approx(1500.0) and m.unit == "mm2"
    assert m.coords == {"x": 10.0, "y": 10.0, "width": 100.0, "height": 60.0}


def test_행_열_간격이_다른_영상은_방향별로_곱한다(repo, storage, case):
    img = make_image(repo, storage, case, synthetic([0.2, 0.5]))  # (행 0.2, 열 0.5)
    h = add_distance(repo, storage, ADMIN, image_id=img.image_id, x1=0, y1=0, x2=100, y2=0)
    v = add_distance(repo, storage, ADMIN, image_id=img.image_id, x1=0, y1=0, x2=0, y2=100)
    assert h.value == pytest.approx(50.0) and v.value == pytest.approx(20.0)
    assert h.pixel_spacing == (0.2, 0.5)


def test_영상마다_자기_PixelSpacing을_쓴다(repo, storage, case):
    a = make_image(repo, storage, case, synthetic([0.139, 0.139]))
    b = make_image(repo, storage, case, synthetic([0.171, 0.171]))
    va = add_distance(repo, storage, ADMIN, image_id=a.image_id, x1=0, y1=0, x2=100, y2=0).value
    vb = add_distance(repo, storage, ADMIN, image_id=b.image_id, x1=0, y1=0, x2=100, y2=0).value
    assert va == pytest.approx(13.9) and vb == pytest.approx(17.1)


def test_PixelSpacing이_없으면_픽셀_단위로_저장한다(repo, storage, case):
    img = make_image(repo, storage, case, synthetic(None))
    assert get_pixel_spacing(repo, storage, ADMIN, img.image_id) is None
    d = add_distance(repo, storage, ADMIN, image_id=img.image_id, x1=0, y1=0, x2=30, y2=40)
    a = add_area(repo, storage, ADMIN, image_id=img.image_id, x=0, y=0, width=30, height=20)
    assert (d.value, d.unit, d.pixel_spacing) == (pytest.approx(50.0), "px", None)
    assert (a.value, a.unit, a.width, a.height) == (600.0, "px2", 30.0, 20.0)


def test_PixelSpacing은_서버가_읽는다(repo, storage, image):
    assert get_pixel_spacing(repo, storage, REVIEWER, image.image_id) == (0.5, 0.5)
    # 화면이 값을 보낼 방법이 없다: 서비스 함수에 spacing 인자가 없다.
    with pytest.raises(TypeError):
        add_distance(repo, storage, REVIEWER, image_id=image.image_id, x1=0, y1=0, x2=10, y2=0, pixel_spacing=(9, 9))


def test_확대_배율을_바꿔_저장해도_같은_좌표와_값이_저장된다(repo, storage, image):
    saved = []
    for scale in (0.5, 1.0, 2.0, 3.0):
        x1, y1 = point_to_original(20 * scale, 30 * scale, scale)
        x2, y2 = point_to_original(220 * scale, 30 * scale, scale)
        saved.append(add_distance(repo, storage, REVIEWER, image_id=image.image_id, x1=x1, y1=y1, x2=x2, y2=y2))
    assert {(m.coords["x1"], m.coords["x2"], round(m.value, 9)) for m in saved} == {(20.0, 220.0, 100.0)}


# ---------------------------------------------------------------- 거부


@pytest.mark.parametrize(
    "kw",
    [
        dict(x1=5, y1=5, x2=5, y2=5),  # 같은 점
        dict(x1=-1, y1=0, x2=10, y2=10),  # 영상 밖
        dict(x1=0, y1=0, x2=301, y2=10),  # 가로 300을 넘음
        dict(x1=0, y1=0, x2=10, y2=201),  # 세로 200을 넘음
        dict(x1=float("nan"), y1=0, x2=10, y2=10),
    ],
)
def test_잘못된_점은_거부하고_저장하지_않는다(repo, storage, image, kw):
    with pytest.raises(MeasurementEditError):
        add_distance(repo, storage, REVIEWER, image_id=image.image_id, **kw)
    assert list_image_measurements(repo, REVIEWER, image.image_id) == []


@pytest.mark.parametrize(
    "kw",
    [dict(x=0, y=0, width=0, height=5), dict(x=-1, y=0, width=5, height=5), dict(x=290, y=0, width=20, height=5),
     dict(x=0, y=195, width=5, height=10)],
)
def test_잘못된_영역은_거부하고_저장하지_않는다(repo, storage, image, kw):
    with pytest.raises(MeasurementEditError):
        add_area(repo, storage, REVIEWER, image_id=image.image_id, **kw)
    assert list_image_measurements(repo, REVIEWER, image.image_id) == []


def test_없는_영상은_거부한다(repo, storage):
    for bad in ("nope", "", None, "a/b"):
        with pytest.raises(MeasurementEditError):
            add_distance(repo, storage, ADMIN, image_id=bad, x1=0, y1=0, x2=1, y2=1)
        with pytest.raises(MeasurementEditError):
            list_image_measurements(repo, ADMIN, bad)


# ---------------------------------------------------------------- 권한


@pytest.mark.parametrize("actor", [ADMIN, REVIEWER])
def test_관리자와_담당_검토자는_추가_삭제할_수_있다(repo, storage, image, actor):
    m = add_distance(repo, storage, actor, image_id=image.image_id, x1=0, y1=0, x2=10, y2=0)
    assert [x.measurement_id for x in list_image_measurements(repo, actor, image.image_id)] == [m.measurement_id]
    delete_image_measurement(repo, actor, image.image_id, m.measurement_id)
    assert list_image_measurements(repo, actor, image.image_id) == []


@pytest.mark.parametrize("actor", [UPLOADER, OTHER_REVIEWER, OTHER_UPLOADER, NO_ROLE])
def test_권한이_없으면_추가_삭제가_거부된다(repo, storage, image, actor):
    mine = add_distance(repo, storage, REVIEWER, image_id=image.image_id, x1=0, y1=0, x2=10, y2=0)
    with pytest.raises(PermissionDenied):
        add_distance(repo, storage, actor, image_id=image.image_id, x1=0, y1=0, x2=10, y2=0)
    with pytest.raises(PermissionDenied):
        add_area(repo, storage, actor, image_id=image.image_id, x=0, y=0, width=5, height=5)
    with pytest.raises(PermissionDenied):
        delete_image_measurement(repo, actor, image.image_id, mine.measurement_id)
    assert len(repo.list_measurements(image.image_id)) == 1


def test_보기는_케이스를_볼_수_있는_역할만(repo, storage, image):
    add_distance(repo, storage, REVIEWER, image_id=image.image_id, x1=0, y1=0, x2=10, y2=0)
    for actor in (ADMIN, REVIEWER, UPLOADER):  # 등록자 u1은 자기 케이스를 볼 수 있다
        assert len(list_image_measurements(repo, actor, image.image_id)) == 1
    for actor in (OTHER_REVIEWER, OTHER_UPLOADER, NO_ROLE):
        with pytest.raises(PermissionDenied):
            list_image_measurements(repo, actor, image.image_id)


def test_다른_영상의_측정은_이_영상으로_지울_수_없다(repo, storage, case, image):
    other = make_image(repo, storage, case, synthetic([0.5, 0.5]))
    m = add_distance(repo, storage, ADMIN, image_id=other.image_id, x1=0, y1=0, x2=10, y2=0)
    with pytest.raises(MeasurementEditError):
        delete_image_measurement(repo, ADMIN, image.image_id, m.measurement_id)
    assert len(repo.list_measurements(other.image_id)) == 1
