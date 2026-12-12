"""영상 처리 실행 서비스 테스트: 이력 기록, 재실행, 실패 시 정리, 원본 보존, 권한."""

import pytest

from app.core.algorithms import ALGORITHM_VERSION
from app.services.images import upload_image
from app.services.permissions import PermissionDenied
from app.services.processing import (
    CLAHE,
    MEDIAN,
    OTSU,
    ProcessingError,
    list_image_runs,
    load_run_result,
    run_processing,
)
from app.services.repo import RUN_KIND_AI, RUN_KIND_IMAGE
from app.services.storage import FileStorage, sha256_of
from tests.fakes.memory_repo import InMemoryRepo
from tests.test_images import DICOM, OTHER_REVIEWER, REVIEWER, UPLOADER, case  # noqa: F401  (case 픽스처)

ADMIN = {"uid": "a1", "role": "admin"}


@pytest.fixture
def repo():
    return InMemoryRepo()


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


@pytest.fixture
def image(repo, storage, case):
    return upload_image(repo, storage, ADMIN, case_id=case.case_id, filename="a.dcm", data=DICOM).image


def run(repo, storage, image, actor=REVIEWER, algorithm=MEDIAN, params=None, **kw):
    if params is None:
        params = {MEDIAN: {"kernel_size": 3}, CLAHE: {"clip_limit": 2.0, "tile_grid_size": 4}, OTSU: {}}[algorithm]
    return run_processing(repo, storage, actor, image_id=image.image_id, algorithm=algorithm, params=params, **kw)


@pytest.mark.parametrize("algorithm", [MEDIAN, CLAHE, OTSU])
def test_세_알고리즘을_실행하면_이력과_결과파일이_남는다(repo, storage, image, algorithm):
    out = run(repo, storage, image, algorithm=algorithm, level=1500, width=3000)
    r = out.run
    assert not out.reused
    assert (r.algorithm, r.version, r.kind, r.actor_uid) == (algorithm, ALGORITHM_VERSION, RUN_KIND_IMAGE, "r1")
    assert r.params["window"] == {"level": 1500.0, "width": 3000.0}  # 사용한 windowing 기록
    assert r.result_path == f"{image.case_id}/{image.image_id}/results/{r.run_key}.png"
    assert storage.exists(r.result_path)
    assert repo.list_runs(image.image_id)[0].run_id == r.run_id
    _, arr = load_run_result(repo, storage, REVIEWER, r.run_id)
    assert arr.shape == (64, 48)


def test_Otsu는_임계값을_특징값에_남긴다(repo, storage, image):
    r = run(repo, storage, image, algorithm=OTSU).run
    assert isinstance(r.features["otsu_threshold"], int)


def test_ROI를_주면_ROI와_결과_영상의_통계가_기록된다(repo, storage, image):
    r = run(repo, storage, image, roi=(2, 3, 4, 5)).run
    assert r.roi == {"x": 2, "y": 3, "width": 4, "height": 5}
    assert r.features["roi_stats"]["area"] == 20
    assert set(r.features["roi_stats"]) == {"mean", "std", "min", "max", "area"}


def test_ROI가_영상_밖이면_거부하고_아무것도_남기지_않는다(repo, storage, image):
    with pytest.raises(ProcessingError):
        run(repo, storage, image, roi=(40, 0, 20, 5))
    assert repo.list_runs(image.image_id) == []


def test_같은_조건으로_다시_실행하면_기존_결과를_돌려준다(repo, storage, image):
    first = run(repo, storage, image)
    again = run(repo, storage, image)
    assert again.reused and again.run.run_id == first.run.run_id
    assert len(repo.list_runs(image.image_id)) == 1


def test_조건이_다르면_새_기록이_생긴다(repo, storage, image):
    a = run(repo, storage, image)
    b = run(repo, storage, image, params={"kernel_size": 5})
    c = run(repo, storage, image, level=100, width=50)
    assert len({a.run.run_key, b.run.run_key, c.run.run_key}) == 3
    assert len(repo.list_runs(image.image_id)) == 3


def test_결과_파일이_없어지면_다시_만든다(repo, storage, image):
    first = run(repo, storage, image)
    storage.delete(first.run.result_path)
    again = run(repo, storage, image)
    assert not again.reused and storage.exists(again.run.result_path)


def test_처리_후_원본은_그대로다(repo, storage, image):
    before = storage.read(image.rel_path).sha256
    for alg in (MEDIAN, CLAHE, OTSU):
        run(repo, storage, image, algorithm=alg)
    assert storage.read(image.rel_path, expected_sha256=image.sha256).matches
    assert storage.read(image.rel_path).sha256 == before == image.sha256 == sha256_of(DICOM)


def test_기록_저장이_실패하면_방금_만든_결과_파일을_지운다(repo, storage, image):
    def boom(**kw):
        raise RuntimeError("db down")

    repo.add_run = boom
    with pytest.raises(ProcessingError):
        run(repo, storage, image)
    assert not [p for p in storage.root.rglob("*") if p.is_file() and p.name.endswith(".png")]
    assert storage.exists(image.rel_path)


@pytest.mark.parametrize(
    "algorithm, params",
    [(MEDIAN, {"kernel_size": 4}), (MEDIAN, {"kernel_size": 1.5}), (CLAHE, {"clip_limit": 0, "tile_grid_size": 4}),
     (CLAHE, {"clip_limit": 2.0, "tile_grid_size": 999}), (MEDIAN, {}), (OTSU, {"x": 1}), ("nope", {})],
)
def test_파라미터가_잘못되면_이유를_알리고_기록하지_않는다(repo, storage, image, algorithm, params):
    with pytest.raises(ProcessingError):
        run_processing(repo, storage, ADMIN, image_id=image.image_id, algorithm=algorithm, params=params)
    assert repo.list_runs(image.image_id) == []


def test_잘못된_windowing은_거부(repo, storage, image):
    with pytest.raises(ProcessingError):
        run(repo, storage, image, level=0, width=0)


@pytest.mark.parametrize("actor", [UPLOADER, OTHER_REVIEWER, {"uid": "z", "role": None}])
def test_권한이_없으면_실행이_거부된다(repo, storage, image, actor):
    with pytest.raises(PermissionDenied):
        run(repo, storage, image, actor=actor)
    assert repo.list_runs(image.image_id) == []


def test_원본이_바뀌었으면_처리하지_않는다(repo, storage, image):
    (storage.root / image.rel_path).write_bytes(DICOM + b"x")
    with pytest.raises(ProcessingError, match="sha256"):
        run(repo, storage, image)


def test_이력에서_종류를_구분하고_결과를_다시_열_수_있다(repo, storage, image):
    r = run(repo, storage, image).run
    repo.add_run(
        image_id=image.image_id, algorithm="resnet", version="1", params={}, roi=None,
        result_path=f"{image.case_id}/{image.image_id}/results/ai.json", features={"score": 0.9},
        run_key="ai", actor_uid="r1", kind=RUN_KIND_AI,
    )
    kinds = {x.run_id: x.kind for x in list_image_runs(repo, REVIEWER, image.image_id)}
    assert sorted(kinds.values()) == [RUN_KIND_AI, RUN_KIND_IMAGE]
    assert load_run_result(repo, storage, UPLOADER, r.run_id)[0].run_id == r.run_id  # 등록자도 볼 수 있다
    with pytest.raises(PermissionDenied):
        list_image_runs(repo, OTHER_REVIEWER, image.image_id)
    with pytest.raises(PermissionDenied):
        load_run_result(repo, storage, OTHER_REVIEWER, r.run_id)


def test_다른_영상의_결과가_섞이지_않는다(repo, storage, case):
    a = upload_image(repo, storage, ADMIN, case_id=case.case_id, filename="a.dcm", data=DICOM).image
    b = upload_image(repo, storage, ADMIN, case_id=case.case_id, filename="b.dcm", data=DICOM).image
    ra, rb = run(repo, storage, a).run, run(repo, storage, b).run
    assert ra.run_key != rb.run_key and ra.result_path != rb.result_path
    assert [r.run_id for r in repo.list_runs(a.image_id)] == [ra.run_id]


# ---------------------------------------------------------------- PR #33 리뷰 반영


def test_같은_조건_재실행은_알고리즘을_다시_돌리지_않는다(repo, storage, image, monkeypatch):
    from app.services import processing

    first = run(repo, storage, image)

    def must_not_run(*args, **kwargs):
        raise AssertionError("재사용할 때는 알고리즘을 실행하면 안 된다")

    monkeypatch.setattr(processing, "_run_algorithm", must_not_run)
    again = run(repo, storage, image)
    assert again.reused and again.run.run_id == first.run.run_id


def test_기존_결과_파일을_읽지_못하면_ProcessingError(repo, storage, image, monkeypatch):
    from app.services.storage import StorageIOError

    run(repo, storage, image)
    monkeypatch.setattr(repo, "find_run", lambda image_id, run_key: None)  # 기록 없이 파일만 남은 상황
    real_read = storage.read

    def read(rel_path, **kw):
        if "/results/" in rel_path:
            raise StorageIOError("결과 파일을 읽지 못했습니다.")
        return real_read(rel_path, **kw)

    monkeypatch.setattr(storage, "read", read)
    with pytest.raises(ProcessingError, match="읽지 못했습니다"):
        run(repo, storage, image)


def test_이력_실행자는_이메일로_보여_준다(repo, storage, image):
    from app.services.processing import run_actor_emails

    repo.put_user("r1", "reviewer@example.com", "reviewer")
    run(repo, storage, image)
    run(repo, storage, image, actor=ADMIN, algorithm=OTSU)  # a1은 사용자 문서가 없다
    runs = list_image_runs(repo, REVIEWER, image.image_id)
    assert run_actor_emails(repo, runs) == {"r1": "reviewer@example.com"}
