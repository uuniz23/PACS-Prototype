"""AI 추론 실행과 기록 서비스 (폐렴 의심 점수·판정).

실행 순서
    1. 권한 검사 `ai.infer` (관리자, 내 담당 검토자. 처리 실행과 같은 기준)
    2. 임계값 검사 → run_key 계산 (영상 ID, 모델 이름, 가중치 이름, 임계값)
    3. 같은 조건의 기록(`find_run`)이 있으면 모델을 돌리지 않고 그것을 돌려준다
    4. 저장된 원본을 읽고 sha256 확인(다르면 추론하지 않는다) → DICOM 불러오기
    5. 모델 불러오기(화면은 st.cache_resource로 한 번만) → 점수 계산 → 판정
    6. runs에 기록 (종류 ai_classification, 결과 영상이 없으므로 result_path는 비워 둔다)

기록하는 값
    algorithm = 모델 이름, version = 가중치 이름, roi = None
    params   = {suspect_threshold, normal_threshold}
    features = {score, judgment, model, weights, target, input_scaling, inference_seconds, model_load_seconds}
    input_scaling: 전처리에서 밝기를 맞춘 방식(fixed / minmax). minmax면 화면이 "점수가 흔들릴 수 있음"을 알린다.
    키 이름은 `app/services/report.py`의 AI_* 상수를 쓴다(요약 리포트가 같은 이름으로 읽는다).

실패하면 `AIInferenceError`를 낸다. `reason`으로 이유를 구분하고 `message`는 화면에 그대로 보여 준다.
이 파일은 streamlit과 torch를 import하지 않는다(torch는 app/ai/classifier.py가 함수 안에서 불러온다).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.ai import classifier
from app.core.classification import (
    DEFAULT_NORMAL_THRESHOLD,
    DEFAULT_SUSPECT_THRESHOLD,
    JUDGMENT_LABELS,
    ClassificationError,
    check_thresholds,
    judge,
)
from app.core.dicom import DicomImage, DicomReadError, load_dicom
from app.core.report import DISCLAIMER  # noqa: F401  (화면이 이 모듈에서 가져다 쓴다)
from app.core.run_key import RunKeyError, make_run_key
from app.services.permissions import AI_INFER, CASE_VIEW, require, uid_of
from app.services.repo import RUN_KIND_AI, Repo, RepoError, RunRecord
from app.services.report import (
    AI_FEATURE_JUDGMENT,
    AI_FEATURE_MODEL,
    AI_FEATURE_SCORE,
    AI_PARAM_NORMAL,
    AI_PARAM_SUSPECT,
)
from app.services.storage import FileStorage, StorageError, StoredFileNotFoundError



# 실패 이유 (화면은 message를 보여 주고, 테스트는 reason으로 구분한다)
NO_PACKAGE = "no_package"  # torch / torchxrayvision 미설치
NO_WEIGHTS = "no_weights"  # 가중치를 내려받지 못함·불러오지 못함
BAD_IMAGE = "bad_image"  # 깨진 DICOM, 모델에 넣을 수 없는 영상
NO_FILE = "no_file"  # 저장된 원본 파일이 없음
FILE_CHANGED = "file_changed"  # 원본 sha256이 저장된 값과 다름
BAD_THRESHOLD = "bad_threshold"
NOT_FOUND = "not_found"  # 영상·케이스 문서가 없음
FAILED = "failed"  # 그 밖의 오류(읽기 실패, 기록 저장 실패, 예상하지 못한 모델 오류)

ModelLoader = Callable[[], Any]
Scorer = Callable[[Any, DicomImage], float]

# 같은 서버에서 여러 명이 동시에 눌러도 추론은 한 번에 하나씩 한다.
# (CPU·메모리가 작은 서버에서 동시에 여러 번 돌리면 느려지거나 메모리가 부족할 수 있다)
_INFER_LOCK = threading.Lock()


class AIInferenceError(Exception):
    def __init__(self, reason: str, message: str):
        self.reason = reason
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class AIOutcome:
    run: RunRecord
    reused: bool  # True면 같은 조건의 기존 기록을 돌려준 것(모델을 다시 돌리지 않음)


@dataclass(frozen=True)
class AIResultView:
    """화면에 보여 줄 AI 결과 한 건."""

    score: float | None
    judgment: str  # SUSPECT / NORMAL / HOLD (모르면 원래 값)
    judgment_label: str  # 의심 / 정상 / 보류
    model: str
    weights: str
    suspect_threshold: Any
    normal_threshold: Any
    inference_seconds: float | None
    model_load_seconds: float | None
    input_scaling: str  # classifier.FIXED / MINMAX ("" 이면 기록 없음: 이 값이 생기기 전의 기록)


def describe_ai_run(run: RunRecord) -> AIResultView:
    f, p = run.features, run.params
    score = f.get(AI_FEATURE_SCORE)
    judgment = str(f.get(AI_FEATURE_JUDGMENT) or "")
    return AIResultView(
        score=float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
        judgment=judgment,
        judgment_label=JUDGMENT_LABELS.get(judgment, judgment or "-"),
        model=str(f.get(AI_FEATURE_MODEL) or run.algorithm),
        weights=str(f.get("weights") or run.version),
        suspect_threshold=p.get(AI_PARAM_SUSPECT),
        normal_threshold=p.get(AI_PARAM_NORMAL),
        inference_seconds=f.get("inference_seconds"),
        model_load_seconds=f.get("model_load_seconds"),
        input_scaling=str(f.get("input_scaling") or ""),
    )


def _image_and_case(repo: Repo, image_id: str):
    image = repo.get_image(image_id) if isinstance(image_id, str) and image_id else None
    if image is None:
        raise AIInferenceError(NOT_FOUND, "영상을 찾을 수 없습니다.")
    case = repo.get_case(image.case_id)
    if case is None:
        raise AIInferenceError(NOT_FOUND, "케이스를 찾을 수 없습니다.")
    return image, case


def _unavailable(exc: classifier.AIError) -> AIInferenceError:
    """AIUnavailableError를 패키지 없음 / 가중치 없음으로 나눈다(패키지 없음은 ImportError가 원인이다)."""
    if isinstance(exc.__cause__, ImportError):
        return AIInferenceError(NO_PACKAGE, exc.message)
    return AIInferenceError(NO_WEIGHTS, exc.message)


def _read_dicom(storage: FileStorage, image) -> DicomImage:
    try:
        loaded = storage.read(image.rel_path, expected_sha256=image.sha256)
    except StoredFileNotFoundError as exc:
        raise AIInferenceError(NO_FILE, "저장된 원본 파일을 찾을 수 없습니다. 관리자에게 문의해 주세요.") from exc
    except StorageError as exc:
        raise AIInferenceError(FAILED, exc.message) from exc
    if not loaded.matches:
        raise AIInferenceError(
            FILE_CHANGED, "원본 파일의 sha256이 저장된 값과 달라 추론하지 않았습니다. 관리자에게 문의해 주세요."
        )
    try:
        return load_dicom(loaded.data)
    except DicomReadError as exc:
        raise AIInferenceError(BAD_IMAGE, f"영상을 읽을 수 없어 추론하지 못했습니다. {exc}") from exc


def make_ai_run_key(image_id: str, params: dict[str, Any]) -> str:
    return make_run_key(image_id, classifier.MODEL_NAME, classifier.WEIGHTS, params, None)


def run_ai_inference(
    repo: Repo,
    storage: FileStorage,
    actor: Any,
    *,
    image_id: str,
    suspect_threshold: float = DEFAULT_SUSPECT_THRESHOLD,
    normal_threshold: float = DEFAULT_NORMAL_THRESHOLD,
    load_model: ModelLoader | None = None,
    score_image: Scorer | None = None,
) -> AIOutcome:
    """영상 한 장의 폐렴 의심 점수를 계산하고 판정해 runs에 기록한다.

    load_model   모델을 돌려주는 함수(화면은 cache_resource로 감싼 것을 넘긴다). 기본은 classifier.load_model
    score_image  (모델, DICOM) → 0~1 점수. 기본은 classifier.predict_score. 테스트는 고정 점수 함수를 넘긴다
    """
    image, case = _image_and_case(repo, image_id)
    require(actor, AI_INFER, case)

    try:
        check_thresholds(suspect_threshold, normal_threshold)
    except ClassificationError as exc:
        raise AIInferenceError(BAD_THRESHOLD, f"임계값을 확인해 주세요. {exc}") from exc
    params = {AI_PARAM_SUSPECT: float(suspect_threshold), AI_PARAM_NORMAL: float(normal_threshold)}
    try:
        run_key = make_ai_run_key(image.image_id, params)
    except RunKeyError as exc:
        raise AIInferenceError(BAD_THRESHOLD, f"추론 조건을 기록할 수 없습니다. {exc}") from exc

    existing = _find_ai_run(repo, image.image_id, run_key)
    if existing is not None:
        return AIOutcome(existing, reused=True)

    dicom = _read_dicom(storage, image)
    load_model = load_model or classifier.load_model
    score_image = score_image or classifier.predict_score

    with _INFER_LOCK:
        # 기다리는 동안 다른 사람이 같은 조건으로 실행했을 수 있다. 다시 찾아 중복 기록을 막는다.
        existing = _find_ai_run(repo, image.image_id, run_key)
        if existing is not None:
            return AIOutcome(existing, reused=True)

        started = time.perf_counter()
        try:
            model = load_model()
        except classifier.AIUnavailableError as exc:
            raise _unavailable(exc) from exc
        except Exception as exc:  # 예상하지 못한 불러오기 오류
            raise AIInferenceError(NO_WEIGHTS, f"AI 모델을 불러오지 못했습니다: {exc}") from exc
        loaded = time.perf_counter()
        try:
            score = float(score_image(model, dicom))
        except classifier.AIInputError as exc:
            raise AIInferenceError(BAD_IMAGE, f"이 영상은 모델에 넣을 수 없습니다. {exc.message}") from exc
        except classifier.AIUnavailableError as exc:
            raise _unavailable(exc) from exc
        except Exception as exc:
            raise AIInferenceError(FAILED, f"추론 중 오류가 났습니다: {exc}") from exc
        finished = time.perf_counter()

        try:
            judgment = judge(score, suspect_threshold, normal_threshold)
        except ClassificationError as exc:  # 점수가 0~1 밖(NaN 등)
            raise AIInferenceError(FAILED, f"모델 점수가 올바르지 않습니다: {score!r}") from exc

        features = {
            AI_FEATURE_SCORE: round(score, 6),
            AI_FEATURE_JUDGMENT: judgment,
            AI_FEATURE_MODEL: classifier.MODEL_NAME,
            "weights": classifier.WEIGHTS,
            "target": classifier.TARGET_LABEL,
            "input_scaling": _scaling(dicom),
            "inference_seconds": round(finished - loaded, 3),
            "model_load_seconds": round(loaded - started, 3),  # 캐시된 모델이면 거의 0
        }
        try:
            run = repo.add_run(
                image_id=image.image_id,
                algorithm=classifier.MODEL_NAME,
                version=classifier.WEIGHTS,
                params=params,
                roi=None,
                result_path=None,
                features=features,
                run_key=run_key,
                actor_uid=uid_of(actor),
                kind=RUN_KIND_AI,
            )
        except Exception as exc:
            raise AIInferenceError(FAILED, "추론 기록을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.") from exc
    return AIOutcome(run, reused=False)


def _scaling(dicom: DicomImage) -> str:
    meta = getattr(dicom, "meta", None)
    return classifier.scaling_mode(dicom.pixels, getattr(meta, "bits_stored", None))


def _find_ai_run(repo: Repo, image_id: str, run_key: str) -> RunRecord | None:
    try:
        found = repo.find_run(image_id, run_key)
    except RepoError:
        return None
    return found if found is not None and found.kind == RUN_KIND_AI else None


def get_ai_run(repo: Repo, actor: Any, run_id: str) -> RunRecord | None:
    """AI 추론 기록 한 건(없거나 AI 기록이 아니면 None). 케이스를 볼 권한이 있어야 한다."""
    try:
        run = repo.get_run(run_id) if isinstance(run_id, str) and run_id else None
    except RepoError:
        return None
    if run is None or run.kind != RUN_KIND_AI:
        return None
    _image, case = _image_and_case(repo, run.image_id)
    require(actor, CASE_VIEW, case)
    return run


def latest_ai_run(repo: Repo, actor: Any, image_id: str) -> RunRecord | None:
    """영상의 가장 최근 AI 추론 기록(없으면 None). 케이스를 볼 권한이 있어야 한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, CASE_VIEW, case)
    try:
        runs = repo.list_runs(image.image_id)  # 최신이 먼저
    except RepoError as exc:
        raise AIInferenceError(FAILED, "AI 추론 기록을 불러오지 못했습니다.") from exc
    return next((r for r in runs if r.kind == RUN_KIND_AI), None)
