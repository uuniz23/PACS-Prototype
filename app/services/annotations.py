"""박스(정답 표시) 조회·추가·수정·삭제 서비스.

- 박스는 AI 결과가 아니라 데이터에 붙은 정답 표시다. 좌표는 원본 영상의 픽셀 좌표로 저장한다.
- 보기는 케이스를 볼 수 있는 역할, 편집은 `annotation.edit`(관리자, 내 담당 검토자)만 가능하다.
  편집 함수는 맨 앞에서 `require()`로 권한을 검사한다. 화면의 버튼 숨김은 편의일 뿐이다.
- 영상 범위는 저장된 DICOM 헤더의 크기로 검사한다(화면이 보낸 크기를 믿지 않는다).
"""

from __future__ import annotations

from typing import Any

from app.core.annotations import AnnotationError, Box, make_box, validate_box
from app.core.dicom import DicomReadError, load_dicom
from app.services.permissions import ANNOTATION_EDIT, CASE_VIEW, require, uid_of
from app.services.repo import AnnotationRecord, ImageRecord, Repo, RepoError
from app.services.storage import FileStorage, StorageError


class AnnotationEditError(Exception):
    """박스 요청이 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def _image_and_case(repo: Repo, image_id: str):
    image = repo.get_image(image_id) if isinstance(image_id, str) and image_id else None
    if image is None:
        raise AnnotationEditError("영상을 찾을 수 없습니다.")
    case = repo.get_case(image.case_id)
    if case is None:
        raise AnnotationEditError("케이스를 찾을 수 없습니다.")
    return image, case


def _image_size(storage: FileStorage, image: ImageRecord) -> tuple[int, int]:
    """(가로, 세로) 픽셀 수. 저장된 파일 헤더에서 읽는다."""
    try:
        meta = load_dicom(storage.read(image.rel_path).data).meta
    except StorageError as exc:
        raise AnnotationEditError(exc.message) from exc
    except DicomReadError as exc:
        raise AnnotationEditError(f"영상을 읽을 수 없어 범위를 확인하지 못했습니다. {exc}") from exc
    return meta.columns, meta.rows


def _label(label: Any) -> str:
    if not isinstance(label, str) or not label.strip():
        raise AnnotationEditError("라벨을 입력해 주세요.")
    return label.strip()


def _checked_box(storage: FileStorage, image: ImageRecord, x, y, width, height) -> Box:
    w, h = _image_size(storage, image)
    try:
        return validate_box(make_box(x, y, width, height), w, h)
    except AnnotationError as exc:
        raise AnnotationEditError(f"박스를 저장할 수 없습니다. {exc}") from exc


def list_image_annotations(repo: Repo, actor: Any, image_id: str) -> list[AnnotationRecord]:
    """영상의 박스 목록(먼저 만든 것이 먼저). 케이스를 볼 권한이 있어야 한다. 박스가 없으면 빈 목록."""
    image, case = _image_and_case(repo, image_id)
    require(actor, CASE_VIEW, case)
    return repo.list_annotations(image.image_id)


def add_box(
    repo: Repo, storage: FileStorage, actor: Any, *, image_id: str, x, y, width, height, label: str
) -> AnnotationRecord:
    image, case = _image_and_case(repo, image_id)
    require(actor, ANNOTATION_EDIT, case)
    label = _label(label)
    box = _checked_box(storage, image, x, y, width, height)
    try:
        return repo.add_annotation(
            image_id=image.image_id, x=box.x, y=box.y, width=box.width, height=box.height,
            label=label, author_uid=uid_of(actor),
        )
    except RepoError as exc:
        raise AnnotationEditError(f"박스를 저장하지 못했습니다. {exc}") from exc


def _existing(repo: Repo, annotation_id: str):
    ann = repo.get_annotation(annotation_id) if isinstance(annotation_id, str) and annotation_id else None
    if ann is None:
        raise AnnotationEditError("박스를 찾을 수 없습니다.")
    image, case = _image_and_case(repo, ann.image_id)
    return ann, image, case


def update_box(
    repo: Repo, storage: FileStorage, actor: Any, annotation_id: str, *, x, y, width, height, label: str
) -> AnnotationRecord:
    ann, image, case = _existing(repo, annotation_id)
    require(actor, ANNOTATION_EDIT, case)
    label = _label(label)
    box = _checked_box(storage, image, x, y, width, height)
    try:
        return repo.update_annotation(
            ann.annotation_id, x=box.x, y=box.y, width=box.width, height=box.height, label=label
        )
    except RepoError as exc:
        raise AnnotationEditError(f"박스를 저장하지 못했습니다. {exc}") from exc


def delete_box(repo: Repo, actor: Any, annotation_id: str) -> None:
    ann, _image, case = _existing(repo, annotation_id)
    require(actor, ANNOTATION_EDIT, case)
    try:
        repo.delete_annotation(ann.annotation_id)
    except RepoError as exc:
        raise AnnotationEditError(f"박스를 지우지 못했습니다. {exc}") from exc
