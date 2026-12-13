"""app.services.images 테스트: 업로드 정상·실패(형식, 깨진 파일, 크기, 권한, 문서 저장 실패)와 다시 읽기.

실패한 업로드는 디스크(임시 폴더)에도 DB(InMemoryRepo)에도 아무것도 남기지 않아야 한다.
"""

import io

import numpy as np
import pytest

from app.services.cases import register_case
from app.services.images import ImageError, list_case_images, load_stored_image, upload_image
from app.services.permissions import PermissionDenied
from app.services.repo import STATUS_ASSIGNED, RepoError
from app.services.storage import FileStorage, StorageIOError
from tests.conftest import build_dataset
from tests.fakes.memory_repo import InMemoryRepo

ADMIN = {"uid": "a1", "role": "admin"}
REVIEWER = {"uid": "r1", "role": "reviewer"}
OTHER_REVIEWER = {"uid": "r2", "role": "reviewer"}
UPLOADER = {"uid": "u1", "role": "uploader"}
OTHER_UPLOADER = {"uid": "u2", "role": "uploader"}
NO_ROLE = {"uid": "x1", "role": None}


def dicom_bytes(**options) -> bytes:
    pixels = np.arange(64 * 48, dtype=np.uint16).reshape(64, 48)
    buffer = io.BytesIO()
    build_dataset(pixels, **options).save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


def dicom_bytes_without_pixels() -> bytes:
    buffer = io.BytesIO()
    build_dataset(None).save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


DICOM = dicom_bytes()


@pytest.fixture
def repo():
    return InMemoryRepo()


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


@pytest.fixture
def case(repo):
    """u1이 등록하고 r1이 담당인 케이스."""
    c = register_case(repo, UPLOADER, exam_type="chest_xray_pa")
    return repo.change_status(c.case_id, to_status=STATUS_ASSIGNED, actor_uid="a1", event="assign", assignee_uid="r1")


def files_in(storage):
    if not storage.root.exists():
        return []
    return sorted(p.relative_to(storage.root).as_posix() for p in storage.root.rglob("*") if p.is_file())


def assert_nothing_saved(repo, storage, case):
    assert repo.list_images(case.case_id) == []
    assert files_in(storage) == []


def upload(repo, storage, actor, case, *, filename="x.dcm", data=DICOM, **kw):
    return upload_image(repo, storage, actor, case_id=case.case_id, filename=filename, data=data, **kw)


# ---------------------------------------------------------------- 정상


def test_업로드하면_파일과_문서가_저장되고_다시_읽으면_해시가_같다(repo, storage, case):
    result = upload(repo, storage, UPLOADER, case, make_id=lambda: "img1")
    image = result.image

    assert image.image_id == "img1"
    assert image.rel_path == f"{case.case_id}/img1/original.dcm"  # 상대 경로만 저장
    assert image.fmt == "dicom" and image.uploader_uid == "u1"
    assert image.size_bytes == len(DICOM)
    assert repo.list_images(case.case_id) == [image]
    assert (storage.root / image.rel_path).read_bytes() == DICOM  # 원본 그대로

    stored = load_stored_image(repo, storage, UPLOADER, "img1")
    assert stored.data == DICOM and stored.sha256_matches


def test_메타정보는_화면용으로만_돌려준다(repo, storage, case):
    result = upload(repo, storage, ADMIN, case)
    assert (result.meta.rows, result.meta.columns) == (64, 48)
    assert result.meta.view_position == "PA"
    assert not hasattr(result.image, "rows")  # DB 문서에는 메타정보가 없다


def test_확장자는_대소문자를_가리지_않는다(repo, storage, case):
    upload(repo, storage, UPLOADER, case, filename="SCAN.DCM")
    assert len(repo.list_images(case.case_id)) == 1


def test_JPEG_압축_DICOM도_올릴_수_있다(repo, storage, case):
    pixels = np.random.default_rng(0).integers(0, 255, (32, 32), dtype=np.uint8)
    buffer = io.BytesIO()
    build_dataset(pixels, jpeg=True).save_as(buffer, enforce_file_format=True)
    upload(repo, storage, UPLOADER, case, data=buffer.getvalue())
    assert len(repo.list_images(case.case_id)) == 1


def test_같은_케이스에_여러_장을_올리면_각각_다른_폴더에_저장된다(repo, storage, case):
    a = upload(repo, storage, UPLOADER, case).image
    b = upload(repo, storage, UPLOADER, case).image
    assert a.rel_path != b.rel_path
    assert [i.image_id for i in list_case_images(repo, UPLOADER, case.case_id)] == [a.image_id, b.image_id]


# ---------------------------------------------------------------- 권한


@pytest.mark.parametrize("actor", [ADMIN, REVIEWER, UPLOADER])
def test_관리자_담당_검토자_등록한_등록자는_올릴_수_있다(repo, storage, case, actor):
    upload(repo, storage, actor, case)
    assert len(repo.list_images(case.case_id)) == 1


@pytest.mark.parametrize("actor", [OTHER_REVIEWER, OTHER_UPLOADER, NO_ROLE, None])
def test_권한이_없으면_거부하고_아무것도_남기지_않는다(repo, storage, case, actor):
    with pytest.raises(PermissionDenied):
        upload(repo, storage, actor, case)
    assert_nothing_saved(repo, storage, case)


def test_권한_검사가_파일_검사보다_먼저다(repo, storage, case):
    with pytest.raises(PermissionDenied):
        upload(repo, storage, OTHER_UPLOADER, case, filename="x.png", data=b"")


@pytest.mark.parametrize("case_id", ["nope", "", "a/b"])
def test_없는_케이스에는_올릴_수_없다(repo, storage, case_id):
    with pytest.raises(ImageError, match="케이스"):
        upload_image(repo, storage, ADMIN, case_id=case_id, filename="x.dcm", data=DICOM)
    assert files_in(storage) == []


# ---------------------------------------------------------------- 형식·내용·크기


@pytest.mark.parametrize("filename", ["x.png", "x.jpg", "x.dcm.zip", "x", "", "dcm"])
def test_지원하지_않는_형식은_거부(repo, storage, case, filename):
    with pytest.raises(ImageError, match="형식"):
        upload(repo, storage, UPLOADER, case, filename=filename)
    assert_nothing_saved(repo, storage, case)


@pytest.mark.parametrize(
    "data",
    [b"not a dicom file at all", DICOM[: len(DICOM) // 2], dicom_bytes_without_pixels()],
    ids=["DICOM_아님", "잘린_파일", "픽셀_없음"],
)
def test_깨진_DICOM은_거부(repo, storage, case, data):
    with pytest.raises(ImageError, match="DICOM"):
        upload(repo, storage, UPLOADER, case, data=data)
    assert_nothing_saved(repo, storage, case)


def test_빈_파일은_거부(repo, storage, case):
    with pytest.raises(ImageError, match="빈 파일"):
        upload(repo, storage, UPLOADER, case, data=b"")
    assert_nothing_saved(repo, storage, case)


def test_크기_상한을_넘으면_거부(repo, tmp_path, case):
    storage = FileStorage(tmp_path / "u", max_file_bytes=len(DICOM) - 1)
    with pytest.raises(ImageError, match="너무 큽니다"):
        upload(repo, storage, UPLOADER, case)
    assert_nothing_saved(repo, storage, case)


def test_전체_용량이_차면_거부(repo, tmp_path, case):
    storage = FileStorage(tmp_path / "u", max_total_bytes=len(DICOM) + 10)
    upload(repo, storage, UPLOADER, case)
    with pytest.raises(ImageError, match="저장 공간"):
        upload(repo, storage, UPLOADER, case)
    assert len(repo.list_images(case.case_id)) == 1


# ---------------------------------------------------------------- 문서 저장 실패


class BrokenAddImageRepo(InMemoryRepo):
    def add_image(self, **kwargs):
        raise RepoError("Firestore 연결 실패(가짜)")


def test_문서_저장이_실패하면_저장한_파일을_지운다(storage):
    repo = BrokenAddImageRepo()
    case = register_case(repo, UPLOADER, exam_type="chest_xray_pa")
    with pytest.raises(ImageError, match="취소"):
        upload(repo, storage, UPLOADER, case)
    assert_nothing_saved(repo, storage, case)


def test_같은_image_id가_이미_디스크에_있으면_덮어쓰지_않는다(repo, storage, case):
    first = upload(repo, storage, UPLOADER, case, make_id=lambda: "same").image
    with pytest.raises(ImageError):
        upload(repo, storage, UPLOADER, case, data=dicom_bytes(ViewPosition="AP"), make_id=lambda: "same")
    assert (storage.root / first.rel_path).read_bytes() == DICOM
    assert repo.list_images(case.case_id) == [first]


# ---------------------------------------------------------------- 다시 읽기


def test_파일이_바뀌면_읽을_때_알려준다(repo, storage, case):
    image = upload(repo, storage, UPLOADER, case).image
    (storage.root / image.rel_path).write_bytes(DICOM + b"x")
    stored = load_stored_image(repo, storage, UPLOADER, image.image_id)
    assert not stored.sha256_matches


def test_파일이_없어지면_읽을_때_오류(repo, storage, case):
    image = upload(repo, storage, UPLOADER, case).image
    (storage.root / image.rel_path).unlink()
    with pytest.raises(ImageError, match="찾을 수 없습니다") as exc:
        load_stored_image(repo, storage, UPLOADER, image.image_id)
    assert image.rel_path in exc.value.message and "다른 PC나 서버" in exc.value.message


def test_볼_권한이_없으면_영상을_읽을_수_없다(repo, storage, case):
    image = upload(repo, storage, UPLOADER, case).image
    with pytest.raises(PermissionDenied):
        load_stored_image(repo, storage, OTHER_UPLOADER, image.image_id)
    with pytest.raises(PermissionDenied):
        list_case_images(repo, OTHER_REVIEWER, case.case_id)


@pytest.mark.parametrize("image_id", ["nope", "", None])
def test_없는_영상은_오류(repo, storage, image_id):
    with pytest.raises(ImageError):
        load_stored_image(repo, storage, ADMIN, image_id)


# ---------------------------------------------------------------- 디스크 오류


def test_저장_위치가_잘못되면_traceback_대신_안내문(repo, tmp_path, case):
    (tmp_path / "afile").write_text("not a folder")
    storage = FileStorage(tmp_path / "afile" / "uploads")
    with pytest.raises(ImageError, match="root_dir"):
        upload(repo, storage, UPLOADER, case)
    assert repo.list_images(case.case_id) == []


class UndeletableStorage(FileStorage):
    def delete(self, rel_path):
        raise StorageIOError("지우기 실패(가짜)")


def test_정리하다_실패해도_원래_오류를_가리지_않는다(tmp_path):
    repo = BrokenAddImageRepo()
    case = register_case(repo, UPLOADER, exam_type="chest_xray_pa")
    with pytest.raises(ImageError, match="취소"):
        upload(repo, UndeletableStorage(tmp_path / "u"), UPLOADER, case)


# ---------------------------------------------------------------- 등록 영상 자동 점검 (특화 기능 2)


def test_정상_영상은_점검을_통과한_결과가_저장된다(repo, storage, case):
    result = upload(repo, storage, ADMIN, case)
    assert result.image.check_codes == () and repo.get_image(result.image.image_id).check_codes == ()
    assert result.duplicates == ()


def test_검사_구분과_촬영_방향이_다르면_점검_필요로_저장되지만_등록은_된다(repo, storage, case):
    result = upload(repo, storage, ADMIN, case, data=dicom_bytes(ViewPosition="AP"))  # 케이스는 PA
    assert result.image.check_codes == ("view_mismatch",)
    assert [i.image_id for i in repo.list_flagged_images()] == [result.image.image_id]
    assert len(repo.list_images(case.case_id)) == 1


def test_같은_파일을_다시_올리면_중복으로_표시하고_먼저_올린_영상을_알려준다(repo, storage, case):
    first = upload(repo, storage, ADMIN, case)
    second = upload(repo, storage, ADMIN, case)
    assert second.image.check_codes == ("duplicate",)
    assert [i.image_id for i in second.duplicates] == [first.image.image_id]


def test_여러_문제를_정해진_순서로_저장한다(repo, storage, case):
    data = dicom_bytes(ViewPosition="LL", Modality="MR", PixelSpacing=None)
    assert upload(repo, storage, ADMIN, case, data=data).image.check_codes == ("view_mismatch", "not_xray", "no_spacing")


def test_화면용_점검은_점검_전_영상도_계산하고_중복은_양쪽에서_보인다(repo, storage, case):
    from app.core.dicom import load_dicom
    from app.services.images import image_checks

    first = upload(repo, storage, ADMIN, case).image
    second = upload(repo, storage, ADMIN, case).image
    meta = load_dicom(DICOM).meta
    codes, others = image_checks(repo, first, meta, case.exam_type)  # 먼저 올린 쪽에도 중복이 보인다
    assert codes == ["duplicate"] and [i.image_id for i in others] == [second.image_id]
    legacy = repo.add_image(
        case_id=case.case_id, rel_path=f"{case.case_id}/old/original.dcm", fmt="dicom", size_bytes=1,
        sha256="c" * 64, uploader_uid="a1", image_id="old",
    )
    codes, _ = image_checks(repo, legacy, load_dicom(dicom_bytes(ViewPosition="AP")).meta, case.exam_type)
    assert codes == ["view_mismatch"] and repo.get_image("old").check_codes is None  # 화면 계산은 저장하지 않는다


def test_관리자는_점검_전에_올린_영상을_다시_점검해_저장한다(repo, storage, case):
    from app.services.images import flagged_case_counts, recheck_unchecked_images

    data = dicom_bytes(ViewPosition="AP")
    saved = storage.save(f"{case.case_id}/old/original.dcm", data)
    repo.add_image(
        case_id=case.case_id, rel_path=saved.rel_path, fmt="dicom", size_bytes=saved.size_bytes,
        sha256=saved.sha256, uploader_uid="a1", image_id="old",
    )
    repo.add_image(  # 파일이 이 서버에 없는 영상(다른 PC에서 올림)
        case_id=case.case_id, rel_path=f"{case.case_id}/gone/original.dcm", fmt="dicom", size_bytes=1,
        sha256="d" * 64, uploader_uid="a1", image_id="gone",
    )
    upload(repo, storage, ADMIN, case)  # 이미 점검된 영상은 건너뛴다
    result = recheck_unchecked_images(repo, storage, ADMIN, [case])
    assert (result.checked, result.flagged, result.missing) == (1, 1, ("gone",))
    assert repo.get_image("old").check_codes == ("view_mismatch",)
    assert flagged_case_counts(repo) == {case.case_id: 1}


@pytest.mark.parametrize("actor", [REVIEWER, UPLOADER])
def test_다시_점검은_관리자만_할_수_있다(repo, storage, case, actor):
    from app.services.images import recheck_unchecked_images

    with pytest.raises(PermissionDenied):
        recheck_unchecked_images(repo, storage, actor, [case])
