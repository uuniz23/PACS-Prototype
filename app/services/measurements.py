"""거리·넓이 측정 조회·추가·삭제 서비스.

- 보기는 케이스를 볼 수 있는 역할(`case.view`), 추가·삭제는 박스 편집과 같은 `annotation.edit`
  (관리자, 내 담당 검토자)만 가능하다. 함수 맨 앞에서 `require()`로 검사한다.
- 계산에 쓰는 PixelSpacing과 영상 크기는 저장된 DICOM 헤더에서 서버가 읽는다(화면이 보낸 값을 믿지 않는다).
- 저장값은 계산 당시의 값 그대로다. 화면은 저장된 값을 보여 주고 다시 계산하지 않는다.
이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from typing import Any

from app.core.annotations import AnnotationError, make_box
from app.core.dicom import DicomReadError, load_dicom
from app.core.measure import (
    KIND_AREA,
    KIND_DISTANCE,
    MeasureError,
    measure_area,
    measure_distance,
)
from app.services.permissions import ANNOTATION_EDIT, CASE_VIEW, require, uid_of
from app.services.repo import ImageRecord, MeasurementRecord, Repo, RepoError
from app.services.storage import FileStorage, StorageError


class MeasurementEditError(Exception):
    """측정 요청이 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def _image_and_case(repo: Repo, image_id: str):
    image = repo.get_image(image_id) if isinstance(image_id, str) and image_id else None
    if image is None:
        raise MeasurementEditError("영상을 찾을 수 없습니다.")
    case = repo.get_case(image.case_id)
    if case is None:
        raise MeasurementEditError("케이스를 찾을 수 없습니다.")
    return image, case


def _meta(storage: FileStorage, image: ImageRecord):
    try:
        return load_dicom(storage.read(image.rel_path).data).meta
    except StorageError as exc:
        raise MeasurementEditError(exc.message) from exc
    except DicomReadError as exc:
        raise MeasurementEditError(f"영상을 읽을 수 없어 측정하지 못했습니다. {exc}") from exc


def get_pixel_spacing(repo: Repo, storage: FileStorage, actor: Any, image_id: str) -> tuple[float, float] | None:
    """영상의 PixelSpacing (행 간격, 열 간격) mm. 값이 없으면 None. 케이스를 볼 권한이 있어야 한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, CASE_VIEW, case)
    return _meta(storage, image).pixel_spacing


def list_image_measurements(repo: Repo, actor: Any, image_id: str) -> list[MeasurementRecord]:
    """영상의 측정 목록(먼저 만든 것이 먼저). 케이스를 볼 권한이 있어야 한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, CASE_VIEW, case)
    return repo.list_measurements(image.image_id)


def _save(repo: Repo, **fields: Any) -> MeasurementRecord:
    try:
        return repo.add_measurement(**fields)
    except RepoError as exc:
        raise MeasurementEditError(f"측정을 저장하지 못했습니다. {exc}") from exc


def add_distance(
    repo: Repo, storage: FileStorage, actor: Any, *, image_id: str, x1, y1, x2, y2
) -> MeasurementRecord:
    """두 점(원본 픽셀 좌표) 사이 거리를 재서 저장한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, ANNOTATION_EDIT, case)
    meta = _meta(storage, image)
    try:
        result = measure_distance((x1, y1), (x2, y2), meta.pixel_spacing, meta.columns, meta.rows)
    except MeasureError as exc:
        raise MeasurementEditError(f"거리를 잴 수 없습니다. {exc}") from exc
    return _save(
        repo,
        image_id=image.image_id,
        kind=KIND_DISTANCE,
        coords={"x1": x1, "y1": y1, "x2": x2, "y2": y2},
        value=result.value,
        unit=result.unit,
        pixel_spacing=meta.pixel_spacing,
        author_uid=uid_of(actor),
    )


def add_area(
    repo: Repo, storage: FileStorage, actor: Any, *, image_id: str, x, y, width, height
) -> MeasurementRecord:
    """사각 영역(원본 픽셀 좌표)의 폭·높이·넓이를 재서 저장한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, ANNOTATION_EDIT, case)
    meta = _meta(storage, image)
    try:
        box = make_box(x, y, width, height)
        result = measure_area(box, meta.pixel_spacing, meta.columns, meta.rows)
    except (AnnotationError, MeasureError) as exc:
        raise MeasurementEditError(f"넓이를 잴 수 없습니다. {exc}") from exc
    return _save(
        repo,
        image_id=image.image_id,
        kind=KIND_AREA,
        coords={"x": box.x, "y": box.y, "width": box.width, "height": box.height},
        value=result.value,
        unit=result.unit,
        width=result.width,
        height=result.height,
        pixel_spacing=meta.pixel_spacing,
        author_uid=uid_of(actor),
    )


def delete_image_measurement(repo: Repo, actor: Any, image_id: str, measurement_id: str) -> None:
    """측정을 지운다. 그 영상의 측정이 아니면 찾을 수 없다고 거부한다."""
    image, case = _image_and_case(repo, image_id)
    require(actor, ANNOTATION_EDIT, case)
    if measurement_id not in {m.measurement_id for m in repo.list_measurements(image.image_id)}:
        raise MeasurementEditError("측정을 찾을 수 없습니다.")
    try:
        repo.delete_measurement(measurement_id)
    except RepoError as exc:
        raise MeasurementEditError(f"측정을 지우지 못했습니다. {exc}") from exc
