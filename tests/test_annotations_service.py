"""박스 편집 서비스 테스트: 저장·수정·삭제, 범위 검사, 권한."""

import numpy as np
import pytest

from app.services.annotations import AnnotationEditError, add_box, delete_box, list_image_annotations, update_box
from app.services.images import upload_image
from app.services.permissions import PermissionDenied
from app.services.storage import FileStorage
from tests.fakes.memory_repo import InMemoryRepo
from tests.test_images import DICOM, REVIEWER, OTHER_REVIEWER, UPLOADER, case, files_in  # noqa: F401  (case 픽스처)

ADMIN = {"uid": "a1", "role": "admin"}


@pytest.fixture
def repo():
    return InMemoryRepo()


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


@pytest.fixture
def image(repo, storage, case):
    return upload_image(repo, storage, ADMIN, case_id=case.case_id, filename="a.dcm", data=DICOM).image  # 48x64 (가로x세로)


def box(repo, storage, actor, image, **kw):
    args = dict(image_id=image.image_id, x=5, y=6, width=10, height=12, label="lung opacity")
    args.update(kw)
    return add_box(repo, storage, actor, **args)


def test_저장한_박스를_다시_불러오면_원본_좌표와_작성자가_같다(repo, storage, image):
    a = box(repo, storage, REVIEWER, image, x=5.5)
    got = list_image_annotations(repo, REVIEWER, image.image_id)
    assert [(g.x, g.y, g.width, g.height, g.label, g.author_uid) for g in got] == [(5.5, 6, 10, 12, "lung opacity", "r1")]
    assert got[0].created_at == a.created_at


def test_박스가_없는_영상은_빈_목록(repo, image):
    assert list_image_annotations(repo, ADMIN, image.image_id) == []


def test_수정하면_좌표와_수정시간이_바뀐다(repo, storage, image):
    a = box(repo, storage, REVIEWER, image)
    b = update_box(repo, storage, REVIEWER, a.annotation_id, x=1, y=2, width=3, height=4, label="x")
    assert (b.x, b.y, b.width, b.height, b.label) == (1, 2, 3, 4, "x")
    assert b.updated_at >= a.updated_at and b.author_uid == "r1"


def test_삭제하면_사라진다(repo, storage, image):
    a = box(repo, storage, ADMIN, image)
    delete_box(repo, ADMIN, a.annotation_id)
    assert list_image_annotations(repo, ADMIN, image.image_id) == []


@pytest.mark.parametrize(
    "kw",
    [dict(x=-1), dict(y=-1), dict(width=0), dict(height=-3), dict(x=40, width=10), dict(y=60, height=10),
     dict(x=float("nan")), dict(label=" ")],
)
def test_범위_밖이거나_크기가_0이하인_박스는_거부(repo, storage, image, kw):
    with pytest.raises(AnnotationEditError):
        box(repo, storage, REVIEWER, image, **kw)
    assert list_image_annotations(repo, ADMIN, image.image_id) == []


def test_수정할_때도_범위를_검사한다(repo, storage, image):
    a = box(repo, storage, REVIEWER, image)
    with pytest.raises(AnnotationEditError):
        update_box(repo, storage, REVIEWER, a.annotation_id, x=0, y=0, width=999, height=1, label="x")
    assert repo.get_annotation(a.annotation_id).width == 10


@pytest.mark.parametrize("actor", [UPLOADER, OTHER_REVIEWER, {"uid": "z", "role": None}])
def test_권한이_없으면_추가_수정_삭제가_모두_거부(repo, storage, image, actor):
    a = box(repo, storage, ADMIN, image)
    with pytest.raises(PermissionDenied):
        box(repo, storage, actor, image)
    with pytest.raises(PermissionDenied):
        update_box(repo, storage, actor, a.annotation_id, x=1, y=1, width=2, height=2, label="x")
    with pytest.raises(PermissionDenied):
        delete_box(repo, actor, a.annotation_id)
    assert len(repo.list_annotations(image.image_id)) == 1


def test_등록자는_볼_수는_있다(repo, storage, image):
    box(repo, storage, ADMIN, image)
    assert len(list_image_annotations(repo, UPLOADER, image.image_id)) == 1
    with pytest.raises(PermissionDenied):
        list_image_annotations(repo, OTHER_REVIEWER, image.image_id)


def test_없는_영상_박스는_오류(repo, storage):
    with pytest.raises(AnnotationEditError):
        add_box(repo, storage, ADMIN, image_id="nope", x=0, y=0, width=1, height=1, label="a")
    with pytest.raises(AnnotationEditError):
        delete_box(repo, ADMIN, "nope")
