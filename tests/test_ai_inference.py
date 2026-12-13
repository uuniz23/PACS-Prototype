"""AI 추론 서비스 테스트: 권한, 기록 필드, 재실행, 임계값, 오류(패키지·가중치·깨진 영상·파일 없음).

모델은 가짜(고정 점수를 돌려주는 함수)를 넘겨서 torch 없이 돈다(CI).
"""

import builtins

import pytest

from app.ai import classifier
from app.services.ai_inference import (
    BAD_IMAGE,
    BAD_THRESHOLD,
    FILE_CHANGED,
    NO_FILE,
    NO_PACKAGE,
    NO_WEIGHTS,
    AIInferenceError,
    describe_ai_run,
    get_ai_run,
    latest_ai_run,
    run_ai_inference,
)
from app.services.images import upload_image
from app.services.permissions import PermissionDenied
from app.services.processing import MEDIAN, run_processing
from app.services.report import build_report_draft
from app.services.repo import RUN_KIND_AI, RUN_KIND_IMAGE
from app.services.storage import FileStorage, sha256_of
from tests.fakes.memory_repo import InMemoryRepo
from tests.test_images import DICOM, OTHER_REVIEWER, REVIEWER, UPLOADER, case  # noqa: F401  (case 픽스처)

ADMIN = {"uid": "a1", "role": "admin"}
FAKE_MODEL = object()


@pytest.fixture
def repo():
    r = InMemoryRepo()
    r.put_user("r1", "rev@x.com", "reviewer")
    return r


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


@pytest.fixture
def image(repo, storage, case):
    return upload_image(repo, storage, ADMIN, case_id=case.case_id, filename="a.dcm", data=DICOM).image


class FakeModel:
    """고정 점수를 돌려주고 몇 번 불렸는지 센다."""

    def __init__(self, score=0.8):
        self.score = score
        self.loads = 0
        self.calls = 0

    def load(self):
        self.loads += 1
        return FAKE_MODEL

    def predict(self, model, dicom):
        assert model is FAKE_MODEL and dicom.pixels.shape == (64, 48)
        self.calls += 1
        return self.score


def infer(repo, storage, image, actor=REVIEWER, fake=None, **kw):
    fake = fake or FakeModel()
    return run_ai_inference(repo, storage, actor, image_id=image.image_id,
                            load_model=fake.load, score_image=fake.predict, **kw)


def test_추론하면_점수와_판정이_runs에_기록된다(repo, storage, image):
    out = infer(repo, storage, image, fake=FakeModel(0.8123))
    r = out.run
    assert not out.reused
    assert (r.kind, r.algorithm, r.version, r.actor_uid) == (RUN_KIND_AI, classifier.MODEL_NAME, classifier.WEIGHTS, "r1")
    assert r.image_id == image.image_id and r.roi is None and r.result_path == ""
    assert r.params == {"suspect_threshold": 0.55, "normal_threshold": 0.25}
    f = r.features
    assert (f["score"], f["judgment"], f["model"], f["weights"]) == (0.8123, "suspect", classifier.MODEL_NAME, classifier.WEIGHTS)
    assert f["inference_seconds"] >= 0 and f["model_load_seconds"] >= 0
    assert f["input_scaling"] == classifier.FIXED  # 시험 영상은 uint16, BitsStored 16 범위 안
    assert repo.list_runs(image.image_id)[0].run_id == r.run_id


@pytest.mark.parametrize(("score", "judgment", "label"), [(0.9, "suspect", "의심"), (0.1, "normal", "정상"), (0.4, "hold", "보류")])
def test_점수에_따라_의심_정상_보류로_판정한다(repo, storage, image, score, judgment, label):
    r = infer(repo, storage, image, fake=FakeModel(score)).run
    view = describe_ai_run(r)
    assert (r.features["judgment"], view.judgment_label, view.score) == (judgment, label, score)
    assert (view.suspect_threshold, view.normal_threshold) == (0.55, 0.25)


def test_관리자와_담당_검토자는_실행할_수_있다(repo, storage, image):
    assert infer(repo, storage, image, actor=ADMIN).run.actor_uid == "a1"


@pytest.mark.parametrize("actor", [OTHER_REVIEWER, UPLOADER, {"uid": "x", "role": None}])
def test_권한이_없으면_거부하고_모델도_부르지_않는다(repo, storage, image, actor):
    fake = FakeModel()
    with pytest.raises(PermissionDenied):
        infer(repo, storage, image, actor=actor, fake=fake)
    assert fake.loads == 0 and repo.list_runs(image.image_id) == []


def test_같은_조건으로_다시_실행하면_기록이_늘지_않고_모델도_다시_돌리지_않는다(repo, storage, image):
    fake = FakeModel()
    first = infer(repo, storage, image, fake=fake)
    again = infer(repo, storage, image, fake=fake, suspect_threshold=0.55, normal_threshold=0.25)
    assert again.reused and again.run.run_id == first.run.run_id
    assert fake.calls == 1 and len(repo.list_runs(image.image_id)) == 1


def test_임계값을_바꾸면_새_기록이_생긴다(repo, storage, image):
    first = infer(repo, storage, image, fake=FakeModel(0.45))
    second = infer(repo, storage, image, fake=FakeModel(0.45), suspect_threshold=0.4, normal_threshold=0.2)
    assert not second.reused and second.run.run_key != first.run.run_key
    assert (first.run.features["judgment"], second.run.features["judgment"]) == ("hold", "suspect")
    assert len(repo.list_runs(image.image_id)) == 2


def test_영상_처리_기록과_run_key가_섞이지_않는다(repo, storage, image):
    processed = run_processing(repo, storage, REVIEWER, image_id=image.image_id, algorithm=MEDIAN, params={"kernel_size": 3}).run
    ai = infer(repo, storage, image).run
    assert processed.kind == RUN_KIND_IMAGE and ai.kind == RUN_KIND_AI and processed.run_key != ai.run_key


@pytest.mark.parametrize(("suspect", "normal"), [(0.3, 0.5), (1.5, 0.3), (0.5, -0.1), ("0.5", 0.3)])
def test_잘못된_임계값은_거부(repo, storage, image, suspect, normal):
    with pytest.raises(AIInferenceError) as exc:
        infer(repo, storage, image, suspect_threshold=suspect, normal_threshold=normal)
    assert exc.value.reason == BAD_THRESHOLD and repo.list_runs(image.image_id) == []


def _raise_unavailable(from_import: bool):
    def loader():
        try:
            raise ImportError("No module named 'torch'") if from_import else OSError("download failed")
        except (ImportError, OSError) as cause:
            raise classifier.AIUnavailableError("AI 모델을 쓸 수 없습니다.") from cause

    return loader


@pytest.mark.parametrize(("from_import", "reason"), [(True, NO_PACKAGE), (False, NO_WEIGHTS)])
def test_패키지나_가중치가_없으면_정해진_오류(repo, storage, image, from_import, reason):
    with pytest.raises(AIInferenceError) as exc:
        run_ai_inference(repo, storage, REVIEWER, image_id=image.image_id, load_model=_raise_unavailable(from_import))
    assert exc.value.reason == reason and exc.value.message
    assert repo.list_runs(image.image_id) == []


def test_torch가_없을_때_기본_모델을_쓰면_패키지_없음_오류(repo, storage, image, monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.split(".")[0] in ("torch", "torchxrayvision"):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(AIInferenceError) as exc:
        run_ai_inference(repo, storage, REVIEWER, image_id=image.image_id)
    assert exc.value.reason == NO_PACKAGE and "requirements-ai.txt" in exc.value.message


def test_저장된_파일이_없으면_정해진_오류(repo, storage, image):
    storage.delete(image.rel_path)
    fake = FakeModel()
    with pytest.raises(AIInferenceError) as exc:
        infer(repo, storage, image, fake=fake)
    assert exc.value.reason == NO_FILE and fake.loads == 0
    assert repo.list_runs(image.image_id) == []


def test_깨진_영상이면_정해진_오류(repo, storage, case):
    broken = b"not a dicom file at all"
    rel = f"{case.case_id}/broken/original.dcm"
    storage.save(rel, broken)
    image = repo.add_image(case_id=case.case_id, rel_path=rel, fmt="dicom", size_bytes=len(broken),
                           sha256=sha256_of(broken), uploader_uid="a1")
    with pytest.raises(AIInferenceError) as exc:
        infer(repo, storage, image)
    assert exc.value.reason == BAD_IMAGE and repo.list_runs(image.image_id) == []


def test_모델이_영상을_받지_못하면_깨진_영상_오류(repo, storage, image):
    def bad_input(model, dicom):
        raise classifier.AIInputError("값이 모두 같은 영상입니다.")

    with pytest.raises(AIInferenceError) as exc:
        run_ai_inference(repo, storage, REVIEWER, image_id=image.image_id, load_model=lambda: FAKE_MODEL, score_image=bad_input)
    assert exc.value.reason == BAD_IMAGE and repo.list_runs(image.image_id) == []


def test_원본이_바뀌었으면_추론하지_않는다(repo, storage, image):
    path = storage.root / image.rel_path
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(AIInferenceError) as exc:
        infer(repo, storage, image)
    assert exc.value.reason == FILE_CHANGED and repo.list_runs(image.image_id) == []


def test_가장_최근_AI_기록을_찾고_볼_권한을_검사한다(repo, storage, image):
    assert latest_ai_run(repo, REVIEWER, image.image_id) is None
    first = infer(repo, storage, image).run
    run_processing(repo, storage, REVIEWER, image_id=image.image_id, algorithm=MEDIAN, params={"kernel_size": 3})
    assert latest_ai_run(repo, UPLOADER, image.image_id).run_id == first.run_id  # 등록자는 볼 수 있다
    assert get_ai_run(repo, UPLOADER, first.run_id).run_id == first.run_id
    with pytest.raises(PermissionDenied):
        latest_ai_run(repo, OTHER_REVIEWER, image.image_id)
    with pytest.raises(PermissionDenied):
        get_ai_run(repo, OTHER_REVIEWER, first.run_id)


def test_AI가_아닌_기록이나_없는_기록은_None(repo, storage, image):
    processed = run_processing(repo, storage, REVIEWER, image_id=image.image_id, algorithm=MEDIAN, params={"kernel_size": 3}).run
    assert get_ai_run(repo, REVIEWER, processed.run_id) is None
    assert get_ai_run(repo, REVIEWER, "nope") is None


def test_요약_리포트에_AI_결과가_들어간다(repo, storage, image, case):
    infer(repo, storage, image, fake=FakeModel(0.9))
    body = build_report_draft(repo, REVIEWER, case.case_id).body
    ai_part = body.split("## AI 추론 결과")[1].split("##")[0]
    assert classifier.MODEL_NAME in ai_part and "0.9" in ai_part and "폐렴 의심" in ai_part
    assert "의심 0.55 / 정상 0.25" in ai_part


def test_AI_기록은_결과_영상을_읽으려_하면_안내한다(repo, storage, image):
    from app.services.processing import ProcessingError, load_run_result

    r = infer(repo, storage, image).run
    with pytest.raises(ProcessingError, match="결과 영상이 없습니다"):
        load_run_result(repo, storage, REVIEWER, r.run_id)


def test_예전_기록에_전처리_방식이_없어도_보여_줄_수_있다(repo, storage, image):
    r = infer(repo, storage, image).run
    old = repo.add_run(image_id=image.image_id, algorithm=r.algorithm, version=r.version, params=r.params, roi=None,
                       result_path=None, features={"score": 0.2, "judgment": "normal"}, run_key="old", actor_uid="r1",
                       kind=RUN_KIND_AI)
    view = describe_ai_run(old)
    assert view.input_scaling == "" and view.judgment_label == "정상"
