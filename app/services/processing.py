"""영상 처리 실행과 이력 조회 서비스 (Median, CLAHE, Otsu).

실행 순서 (하나라도 실패하면 반쯤 저장된 것이 남지 않는다)
    1. 권한 검사 `run.execute` (관리자, 내 담당 검토자)
    2. 원본을 읽고 sha256 확인 (다르면 처리하지 않는다), windowing으로 uint8 영상 만들기
    3. run_key 계산 → 같은 조건의 기록(`find_run`)이 있으면 알고리즘을 돌리지 않고 그것을 돌려준다
    4. 알고리즘 실행(파라미터 검사 포함) → 결과 PNG를 `<case_id>/<image_id>/results/<run_key>.png`로 저장 (원본은 건드리지 않는다)
    5. `add_run`으로 기록 → 실패하면 4에서 만든 결과 파일을 지운다

기록: 알고리즘, 버전(ALGORITHM_VERSION), 파라미터(+ 사용한 windowing), ROI, 결과 경로, 특징값, 실행자, 종류(image_processing).
ROI 통계는 원본 픽셀 값(rescale 적용, windowing 전) 기준이다. 특징값의 ROI 통계는 결과 영상 기준이다.
이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from app.core import algorithms
from app.core.algorithms import ALGORITHM_VERSION, AlgorithmError
from app.core.dicom import DicomImage, DicomReadError, load_dicom
from app.core.roi import RoiError, roi_stats
from app.core.run_key import RunKeyError, make_run_key, result_file_name
from app.core.viewer import roi_to_dict, stats_to_dict
from app.core.windowing import WindowingError, apply_window, default_window
from app.services.permissions import CASE_VIEW, RUN_EXECUTE, require, uid_of
from app.services.repo import RUN_KIND_IMAGE, Repo, RepoError, RunRecord
from app.services.storage import (
    FileAlreadyExistsError,
    FileStorage,
    StorageError,
    result_path,
    sha256_of,
)

MEDIAN, CLAHE, OTSU = "median", "clahe", "otsu"
ALGORITHM_LABELS = {MEDIAN: "Median 필터", CLAHE: "CLAHE", OTSU: "Otsu 임계값"}
KIND_LABELS = {RUN_KIND_IMAGE: "영상 처리", "ai_classification": "AI 추론"}


class ProcessingError(Exception):
    """처리 요청이 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class RunOutcome:
    run: RunRecord
    reused: bool  # True면 같은 조건의 기존 결과를 그대로 돌려준 것(새로 실행하지 않음)


def _image_and_case(repo: Repo, image_id: str):
    image = repo.get_image(image_id) if isinstance(image_id, str) and image_id else None
    if image is None:
        raise ProcessingError("영상을 찾을 수 없습니다.")
    case = repo.get_case(image.case_id)
    if case is None:
        raise ProcessingError("케이스를 찾을 수 없습니다.")
    return image, case


def _read_original(storage: FileStorage, image) -> DicomImage:
    try:
        loaded = storage.read(image.rel_path, expected_sha256=image.sha256)
    except StorageError as exc:
        raise ProcessingError(exc.message) from exc
    if not loaded.matches:
        raise ProcessingError("원본 파일의 sha256이 저장된 값과 달라 처리하지 않았습니다. 관리자에게 문의해 주세요.")
    try:
        return load_dicom(loaded.data)
    except DicomReadError as exc:
        raise ProcessingError(f"영상을 읽을 수 없습니다. {exc}") from exc


def _window_params(dicom: DicomImage, level, width) -> tuple[float, float]:
    if level is None or width is None:
        d_level, d_width = default_window(dicom)
        level = d_level if level is None else level
        width = d_width if width is None else width
    return float(level), float(width)


def _run_algorithm(algorithm: str, gray: np.ndarray, params: dict[str, Any]) -> tuple[np.ndarray, dict[str, Any]]:
    """(결과 영상, 알고리즘 고유 특징값). 파라미터 오류는 AlgorithmError."""
    if algorithm == MEDIAN:
        return algorithms.median_filter(gray, kernel_size=params["kernel_size"]), {}
    if algorithm == CLAHE:
        return algorithms.clahe(gray, clip_limit=params["clip_limit"], tile_grid_size=params["tile_grid_size"]), {}
    binary, threshold = algorithms.otsu_threshold(gray)
    return binary, {"otsu_threshold": threshold}


_PARAM_NAMES = {MEDIAN: ("kernel_size",), CLAHE: ("clip_limit", "tile_grid_size"), OTSU: ()}


def _encode_png(image: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", np.ascontiguousarray(image))
    if not ok:
        raise ProcessingError("결과 영상을 PNG로 만들 수 없습니다.")
    return buf.tobytes()


def _discard(storage: FileStorage, rel_path: str) -> None:
    try:
        storage.delete(rel_path)
    except StorageError:
        pass


def run_processing(
    repo: Repo,
    storage: FileStorage,
    actor: Any,
    *,
    image_id: str,
    algorithm: str,
    params: dict[str, Any] | None = None,
    level: float | None = None,
    width: float | None = None,
    roi: tuple[int, int, int, int] | None = None,
) -> RunOutcome:
    """영상 한 장에 알고리즘을 실행하고 이력을 남긴다.

    params   알고리즘 파라미터(median: kernel_size, clahe: clip_limit·tile_grid_size, otsu: 없음)
    level, width  처리 전에 쓸 windowing. 생략하면 DICOM 값(없으면 auto_window)
    roi      (x, y, width, height) 원본 픽셀 좌표. 있으면 결과 영상의 ROI 통계를 특징값에 넣는다
    """
    image, case = _image_and_case(repo, image_id)
    require(actor, RUN_EXECUTE, case)

    if algorithm not in ALGORITHM_LABELS:
        raise ProcessingError(f"알 수 없는 알고리즘입니다: {algorithm!r}")
    params = dict(params or {})
    expected = _PARAM_NAMES[algorithm]
    if set(params) != set(expected):
        raise ProcessingError(f"{ALGORITHM_LABELS[algorithm]}의 파라미터는 {list(expected) or '없음'}이어야 합니다.")

    dicom = _read_original(storage, image)
    try:
        level, width = _window_params(dicom, level, width)
        gray = apply_window(dicom.pixels, level, width, invert=dicom.meta.is_monochrome1)
    except WindowingError as exc:
        raise ProcessingError(f"windowing 값이 올바르지 않습니다. {exc}") from exc

    roi_dict = None
    if roi is not None:
        try:
            roi_dict = roi_to_dict(*roi)
            roi_stats(gray, *roi)  # 범위 검사만 한다 (결과 영상은 gray와 크기가 같다)
        except (RoiError, TypeError) as exc:
            raise ProcessingError(f"ROI를 확인해 주세요. {exc}") from exc

    recorded = {**params, "window": {"level": level, "width": width}}
    try:
        run_key = make_run_key(image.image_id, algorithm, ALGORITHM_VERSION, recorded, roi_dict)
    except RunKeyError as exc:
        raise ProcessingError(f"처리 조건을 기록할 수 없습니다. {exc}") from exc

    # 같은 조건의 기록이 있으면 알고리즘을 다시 돌리지 않는다.
    # (기록은 실행이 성공했을 때만 생기므로, 잘못된 파라미터가 기존 기록과 맞을 일은 없다)
    existing = repo.find_run(image.image_id, run_key)
    if existing is not None and storage.exists(existing.result_path):
        return RunOutcome(existing, reused=True)

    # 파라미터 검사는 알고리즘 함수가 한다(작은 영상으로 먼저 돌리지 않고 같은 함수를 쓴다).
    try:
        result, extra = _run_algorithm(algorithm, gray, params)
    except AlgorithmError as exc:
        raise ProcessingError(f"파라미터를 확인해 주세요. {exc}") from exc

    features = dict(extra)
    if roi_dict is not None:
        features["roi_stats"] = stats_to_dict(roi_stats(result, *roi))

    png = _encode_png(result)
    rel_path = result_path(image.case_id, image.image_id, result_file_name(run_key))
    created_file = True
    try:
        storage.save(rel_path, png)
    except FileAlreadyExistsError:
        # 기록 없이 파일만 남아 있는 경우(예전 실패 등). 같은 내용일 때만 다시 쓴다. 덮어쓰지 않는다.
        created_file = False
        try:
            same = sha256_of(storage.read(rel_path).data) == sha256_of(png)
        except StorageError as exc:
            raise ProcessingError(exc.message) from exc
        if not same:
            raise ProcessingError("같은 이름의 결과 파일이 이미 있어 덮어쓰지 않았습니다. 관리자에게 문의해 주세요.") from None
    except StorageError as exc:
        raise ProcessingError(exc.message) from exc

    try:
        run = repo.add_run(
            image_id=image.image_id,
            algorithm=algorithm,
            version=ALGORITHM_VERSION,
            params=recorded,
            roi=roi_dict,
            result_path=rel_path,
            features=features,
            run_key=run_key,
            actor_uid=uid_of(actor),
            kind=RUN_KIND_IMAGE,
        )
    except BaseException as exc:
        if created_file:
            _discard(storage, rel_path)
        if isinstance(exc, Exception):
            raise ProcessingError("처리 기록을 저장하지 못해 실행을 취소했습니다. 잠시 후 다시 시도해 주세요.") from exc
        raise
    return RunOutcome(run, reused=False)


def list_image_runs(repo: Repo, actor: Any, image_id: str) -> list[RunRecord]:
    """영상의 처리·AI 이력(최신이 먼저). 케이스를 볼 권한이 있어야 한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, CASE_VIEW, case)
    try:
        return repo.list_runs(image.image_id)
    except RepoError as exc:
        raise ProcessingError("이력을 불러오지 못했습니다.") from exc


def run_actor_emails(repo: Repo, runs: list[RunRecord]) -> dict[str, str]:
    """이력 표에 보여 줄 실행자 이메일 {uid: email}. 사용자 문서가 없으면 빠진다(화면은 uid를 보여 준다).

    `list_image_runs`로 권한을 검사해 받은 기록만 넘긴다. 같은 사람은 한 번만 읽는다.
    """
    emails: dict[str, str] = {}
    for uid in sorted({r.actor_uid for r in runs}):
        try:
            user = repo.get_user(uid)
        except RepoError:
            continue
        if user is not None:
            emails[uid] = user.email
    return emails


def load_run_result(repo: Repo, storage: FileStorage, actor: Any, run_id: str) -> tuple[RunRecord, np.ndarray]:
    """이력의 결과 영상(uint8 2차원)을 읽는다. 케이스를 볼 권한이 있어야 한다."""
    run = repo.get_run(run_id) if isinstance(run_id, str) and run_id else None
    if run is None:
        raise ProcessingError("실행 기록을 찾을 수 없습니다.")
    _image, case = _image_and_case(repo, run.image_id)
    require(actor, CASE_VIEW, case)
    if run.kind != RUN_KIND_IMAGE or not run.result_path:
        raise ProcessingError("이 기록에는 결과 영상이 없습니다. (AI 추론 기록은 점수와 판정만 남깁니다)")
    try:
        data = storage.read(run.result_path).data
    except StorageError as exc:
        raise ProcessingError(f"결과 영상을 읽을 수 없습니다. {exc.message}") from exc
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        raise ProcessingError("결과 영상 파일이 손상되었습니다.")
    return run, arr
