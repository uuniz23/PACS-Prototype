"""영상 업로드와 저장된 영상 읽기 서비스.

업로드 순서 (하나라도 실패하면 아무것도 남기지 않는다)
    1. 권한 검사: 관리자 / 내 담당 검토자 / 본인이 등록한 등록자 (`image.upload`)
    2. 확장자·크기 검사, `load_dicom()`으로 깨진 파일인지 확인 → 실패하면 저장하지 않음
    3. image_id를 만들고 파일 저장 (`<case_id>/<image_id>/original.dcm`)
    4. `repo.add_image()`로 문서 저장 → 실패하면 3에서 저장한 파일을 지운다
       이때 등록 영상 자동 점검(`core.image_check` + 같은 파일 중복 등록) 결과도 함께 저장한다.
       점검에서 문제가 나와도 등록은 막지 않는다(검토 전에 사람이 확인하도록 표시만 한다).

디스크 오류(권한, 잘못된 저장 루트, 디스크 가득 참)는 `FileStorage`가 `StorageError`로 바꿔 주므로,
이 파일의 함수는 화면에 보여 줄 수 있는 `ImageError`만 낸다(권한 없음은 `PermissionDenied`).

DICOM 메타정보는 검증과 화면 표시에만 쓰고 DB에 저장하지 않는다(점검 결과 코드만 저장한다).
이 파일은 streamlit을 import하지 않는다. 저장소(FileStorage)는 인자로 받는다.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

from app.core.dicom import DicomMeta, DicomReadError, load_dicom
from app.core.image_check import DUPLICATE, check_dicom, ordered
from app.services.permissions import CASE_VIEW, IMAGE_RECHECK, IMAGE_UPLOAD, require, uid_of
from app.services.repo import ImageRecord, Repo, new_id
from app.services.storage import MB, FileStorage, StorageError, StoredFileNotFoundError, original_path

ALLOWED_EXTENSIONS = (".dcm",)
FMT_DICOM = "dicom"
# 영상 정보(Firestore)는 팀이 같이 쓰지만 파일은 올린 컴퓨터(서버)의 디스크에만 있다.
MISSING_FILE_MESSAGE = (
    "이 컴퓨터(서버)에서 영상 파일을 찾을 수 없습니다: {rel_path}. "
    "영상 정보는 팀이 함께 쓰는 Firestore에 있지만 파일은 올린 컴퓨터에만 저장되므로, "
    "다른 PC나 서버에서 올린 영상이면 그곳에서 열어 주세요."
)


class ImageError(Exception):
    """영상 요청이 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class UploadResult:
    image: ImageRecord  # 저장된 문서(경로, 크기, sha256, 점검 결과 등)
    meta: DicomMeta  # 화면 표시용 메타정보(DB에는 저장하지 않음)
    duplicates: tuple[ImageRecord, ...] = ()  # 같은 파일로 이미 등록된 영상(중복 등록 점검)


@dataclass(frozen=True)
class RecheckResult:
    checked: int = 0  # 점검 결과를 저장한 영상 수
    flagged: int = 0  # 그중 문제가 나온 영상 수
    missing: tuple[str, ...] = field(default_factory=tuple)  # 파일이 이 서버에 없어 점검하지 못한 영상 ID


@dataclass(frozen=True)
class StoredImage:
    image: ImageRecord
    data: bytes
    sha256_matches: bool  # False면 저장 후 파일이 바뀐 것이다(화면에 경고)


def _get_case_or_error(repo: Repo, case_id: str):
    case = repo.get_case(case_id) if isinstance(case_id, str) and case_id else None
    if case is None:
        raise ImageError("케이스를 찾을 수 없습니다.")
    return case


def _discard_file(storage: FileStorage, rel_path: str) -> None:
    """업로드를 취소하며 방금 저장한 파일을 지운다. 지우지 못해도 원래 오류를 가리지 않도록 넘어간다."""
    try:
        storage.delete(rel_path)
    except StorageError:
        pass


def upload_image(
    repo: Repo,
    storage: FileStorage,
    actor: Any,
    *,
    case_id: str,
    filename: str,
    data: bytes,
    make_id: Callable[[], str] = new_id,
) -> UploadResult:
    """케이스에 DICOM 영상 한 장을 올린다. `make_id`는 테스트에서 ID를 고정하려는 용도다."""
    # 1. 권한
    case = _get_case_or_error(repo, case_id)
    require(actor, IMAGE_UPLOAD, case)

    # 2. 형식·크기·내용 검사 (여기까지는 아무것도 저장하지 않는다)
    suffix = PurePath(filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise ImageError("지원하지 않는 형식입니다. DICOM(.dcm) 파일만 올릴 수 있습니다.")
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise ImageError("빈 파일입니다.")
    data = bytes(data)
    if len(data) > storage.max_file_bytes:
        raise ImageError(
            f"파일이 너무 큽니다({len(data) / MB:.1f}MB). 한 파일은 {storage.max_file_bytes / MB:g}MB까지 올릴 수 있습니다."
        )
    try:
        dicom = load_dicom(data)
    except DicomReadError as exc:
        raise ImageError(f"DICOM 파일을 읽을 수 없습니다. {exc}") from exc
    duplicates = tuple(repo.find_images_by_sha256(hashlib.sha256(data).hexdigest()))
    codes = check_dicom(dicom.meta, case.exam_type) + ([DUPLICATE] if duplicates else [])

    # 3. 파일 저장
    image_id = make_id()
    rel_path = original_path(case.case_id, image_id)
    try:
        saved = storage.save(rel_path, data)
    except StorageError as exc:
        raise ImageError(exc.message) from exc

    # 4. 문서 저장. 실패하면 방금 저장한 파일을 지워 아무것도 남기지 않는다.
    try:
        record = repo.add_image(
            case_id=case.case_id,
            rel_path=saved.rel_path,
            fmt=FMT_DICOM,
            size_bytes=saved.size_bytes,
            sha256=saved.sha256,
            uploader_uid=uid_of(actor),
            image_id=image_id,
            check_codes=ordered(codes),
        )
    except BaseException as exc:
        _discard_file(storage, saved.rel_path)
        if isinstance(exc, Exception):
            raise ImageError("영상 정보를 저장하지 못해 업로드를 취소했습니다. 잠시 후 다시 시도해 주세요.") from exc
        raise
    return UploadResult(image=record, meta=dicom.meta, duplicates=duplicates)


def image_checks(repo: Repo, image: ImageRecord, meta: DicomMeta, exam_type: str) -> tuple[list[str], list[ImageRecord]]:
    """화면에 보여 줄 점검 결과와 같은 파일로 등록된 다른 영상.

    저장된 결과가 있으면 그것을 쓰고, 점검 기능 전에 올린 영상(None)은 지금 DICOM으로 계산한다(저장은 하지 않는다).
    중복은 지금 DB를 다시 찾아, 먼저 올린 쪽 영상에서도 보이게 한다.
    """
    others = [i for i in repo.find_images_by_sha256(image.sha256) if i.image_id != image.image_id]
    codes = list(image.check_codes) if image.check_codes is not None else check_dicom(meta, exam_type)
    if others:
        codes.append(DUPLICATE)
    return ordered(codes), others


def recheck_unchecked_images(repo: Repo, storage: FileStorage, actor: Any, cases) -> RecheckResult:
    """점검 결과가 없는(점검 기능 전에 올린) 영상을 점검해 저장한다. 관리자만.

    `cases`는 화면에 보이는 케이스들이다. 파일이 이 서버에 없는 영상은 건너뛰고 ID를 돌려준다.
    """
    require(actor, IMAGE_RECHECK)
    checked = flagged = 0
    missing: list[str] = []
    for case in cases:
        for image in repo.list_images(case.case_id):
            if image.check_codes is not None:
                continue
            try:
                meta = load_dicom(storage.read(image.rel_path).data).meta
            except (StoredFileNotFoundError, StorageError, DicomReadError):
                missing.append(image.image_id)
                continue
            codes, _ = image_checks(repo, image, meta, case.exam_type)
            repo.set_image_checks(image.image_id, codes)
            checked += 1
            flagged += bool(codes)
    return RecheckResult(checked=checked, flagged=flagged, missing=tuple(missing))


def flagged_case_counts(repo: Repo) -> dict[str, int]:
    """케이스 ID → 점검에서 문제가 나온 영상 수 (케이스 목록의 "점검 필요" 표시용, 질의 한 번)."""
    counts: dict[str, int] = {}
    for image in repo.list_flagged_images():
        counts[image.case_id] = counts.get(image.case_id, 0) + 1
    return counts


def list_case_images(repo: Repo, actor: Any, case_id: str) -> list[ImageRecord]:
    """케이스의 영상 목록(먼저 올린 것이 먼저). 케이스를 볼 권한이 있어야 한다."""
    case = _get_case_or_error(repo, case_id)
    require(actor, CASE_VIEW, case)
    return repo.list_images(case.case_id)


def load_stored_image(repo: Repo, storage: FileStorage, actor: Any, image_id: str) -> StoredImage:
    """저장된 원본 파일을 읽는다. sha256을 다시 계산해 저장할 때와 다르면 `sha256_matches=False`."""
    image = repo.get_image(image_id) if isinstance(image_id, str) and image_id else None
    if image is None:
        raise ImageError("영상을 찾을 수 없습니다.")
    case = _get_case_or_error(repo, image.case_id)
    require(actor, CASE_VIEW, case)
    try:
        loaded = storage.read(image.rel_path, expected_sha256=image.sha256)
    except StoredFileNotFoundError as exc:
        raise ImageError(MISSING_FILE_MESSAGE.format(rel_path=image.rel_path)) from exc
    except StorageError as exc:
        raise ImageError(exc.message) from exc
    return StoredImage(image=image, data=loaded.data, sha256_matches=loaded.matches)
