"""영상 파일 저장·읽기·삭제 (design.md 4절).

파일은 서버 디스크(로컬에서는 `data/uploads`)의 저장 루트 아래에 두고, DB(`images`)에는
저장 루트 기준 **상대 경로 문자열**과 크기, sha256만 저장한다.

    storage = FileStorage("data/uploads")
    saved = storage.save(original_path(case_id, image_id), data)   # SavedFile(rel_path, size_bytes, sha256)
    loaded = storage.read(saved.rel_path, expected_sha256=saved.sha256)
    if not loaded.matches: ...                                      # 파일이 바뀌었으면 경고
    storage.delete(saved.rel_path)

경로 규칙
- 원본: `<case_id>/<image_id>/original.dcm`
- 처리 결과: `<case_id>/<image_id>/results/<파일 이름>` (원본과 다른 폴더)

지키는 것
- 이미 있는 파일은 덮어쓰지 않는다(원본 보존). 파일을 만들 때 "없을 때만 만들기"로 연다.
- `..`, 절대 경로, 역슬래시처럼 저장 루트 밖으로 나가는 경로는 거부한다. 심볼릭 링크로 밖을 가리키는 것도 거부한다.
- 한 파일 최대 크기와 저장 루트 전체 용량 상한을 넘으면 거부한다.
- 디스크 오류(권한 없음, 저장 루트가 폴더가 아님, 디스크 가득 참 등 `OSError`)도 모두 `StorageError`
  계열로 바꾼다. 화면은 `StorageError`만 잡으면 traceback 대신 안내문을 보여 줄 수 있다.

저장 루트와 상한은 **인자로 받는다**. 이 파일은 streamlit을 import하지 않는다(st.secrets는 화면 쪽에서 읽어
`FileStorage.from_settings()`에 넘긴다). 그래서 테스트는 임시 폴더로 한다.

알려진 한계: 전체 용량 검사와 저장 사이에 다른 업로드가 끼어들면 상한을 조금 넘을 수 있다.
시연용 소수 영상만 두는 이 프로젝트 규모에서는 문제가 되지 않는다고 본다.
"""

from __future__ import annotations

import errno
import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.repo import InvalidValueError, is_valid_id, require_rel_path

MB = 1024 * 1024
GIB = 1024 * 1024 * 1024

DEFAULT_ROOT = "data/uploads"
# 실제 RSNA stage_2_train_images 200장을 재 보니 최소 69KB, 중간 128KB, 최대 185KB였다(JPEG 압축 DICOM).
# - 한 파일 5MB: 가장 큰 파일의 약 27배. 압축하지 않은 1024×1024 16비트 DICOM(약 2MB)도 들어간다.
# - 전체 1GB: 중간 크기로 약 8,000장. 서버 디스크(10GiB)는 OS·가상환경과 나눠 쓰고, 시연용 영상은 소수만 둔다.
DEFAULT_MAX_FILE_MB = 5
DEFAULT_MAX_TOTAL_GB = 1

ORIGINAL_NAME = "original.dcm"
RESULTS_DIR = "results"


# ---------------------------------------------------------------- 예외


class StorageError(Exception):
    """파일 저장 오류의 공통 부모. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class StorageConfigError(StorageError):
    """저장 설정([storage])의 값이 잘못되었다."""


class StoragePathError(StorageError):
    """저장 루트 밖을 가리키거나 형식이 잘못된 경로."""


class FileTooLargeError(StorageError):
    """한 파일 최대 크기를 넘었다."""


class StorageFullError(StorageError):
    """저장 루트 전체 용량 상한을 넘게 된다."""


class FileAlreadyExistsError(StorageError):
    """같은 경로에 파일이 이미 있다(덮어쓰지 않는다)."""


class StoredFileNotFoundError(StorageError):
    """DB에는 경로가 있는데 디스크에 파일이 없다."""


class StorageIOError(StorageError):
    """디스크에 쓰거나 읽지 못했다(권한 없음, 저장 루트가 폴더가 아님, 디스크 가득 참 등).

    원래 오류(`OSError`)는 `__cause__`에 남는다. 화면에는 설정을 확인하라는 안내만 보여 준다.
    """


def _io_error(exc: OSError, action: str) -> StorageIOError:
    if exc.errno == errno.ENOSPC:
        return StorageIOError(f"서버 디스크 공간이 부족해 파일을 {action} 못했습니다. 관리자에게 문의해 주세요.")
    return StorageIOError(
        f"영상 저장 위치에서 파일을 {action} 못했습니다. [storage] root_dir 경로와 쓰기 권한을 확인해 주세요."
    )


# ---------------------------------------------------------------- 결과


@dataclass(frozen=True)
class SavedFile:
    rel_path: str  # 저장 루트 기준 상대 경로 (DB에 이 값을 저장한다)
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class LoadedFile:
    rel_path: str
    data: bytes
    sha256: str  # 지금 다시 계산한 값
    expected_sha256: str | None  # DB에 저장해 둔 값(주지 않았으면 None)

    @property
    def matches(self) -> bool:
        """저장할 때의 sha256과 같은가. 비교할 값이 없으면 True."""
        return self.expected_sha256 is None or self.sha256 == self.expected_sha256


# ---------------------------------------------------------------- 경로 만들기


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _segment(value: object, name: str) -> str:
    """경로의 한 구간으로 쓸 ID. 문서 ID 규칙에 더해 Windows에서 문제가 되는 문자도 막는다."""
    if not is_valid_id(value) or any(ch in str(value) for ch in '\\:*?"<>|\x00'):
        raise StoragePathError(f"{name}을(를) 경로에 쓸 수 없습니다: {value!r}")
    return str(value)


def original_path(case_id: str, image_id: str) -> str:
    """원본 DICOM의 상대 경로: `<case_id>/<image_id>/original.dcm`."""
    return f"{_segment(case_id, 'case_id')}/{_segment(image_id, 'image_id')}/{ORIGINAL_NAME}"


def result_path(case_id: str, image_id: str, file_name: str) -> str:
    """처리 결과의 상대 경로: `<case_id>/<image_id>/results/<file_name>`. 원본과 다른 폴더다."""
    return (
        f"{_segment(case_id, 'case_id')}/{_segment(image_id, 'image_id')}/"
        f"{RESULTS_DIR}/{_segment(file_name, 'file_name')}"
    )


# ---------------------------------------------------------------- 저장소


def _positive_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0 or value == float("inf"):
        raise StorageConfigError(f"[storage] {name}은(는) 0보다 큰 숫자여야 합니다: {value!r}")
    return float(value)


class FileStorage:
    """저장 루트 아래에 파일을 저장한다. 루트 폴더는 처음 저장할 때 만든다."""

    def __init__(
        self,
        root: str | os.PathLike,
        *,
        max_file_bytes: int = DEFAULT_MAX_FILE_MB * MB,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_GB * GIB,
    ):
        for name, value in (("max_file_bytes", max_file_bytes), ("max_total_bytes", max_total_bytes)):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise StorageConfigError(f"{name}은(는) 1 이상의 정수여야 합니다: {value!r}")
        root_text = os.fspath(root)
        if not isinstance(root_text, str) or not root_text.strip():
            raise StorageConfigError("저장 루트(root_dir)가 비어 있습니다.")
        self.root = Path(root_text).expanduser()
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any] | None) -> "FileStorage":
        """secrets.toml의 [storage] 값으로 만든다. 없는 항목은 기본값(로컬 `data/uploads`, 5MB, 1GB).

            [storage]
            root_dir = "data/uploads"
            max_file_mb = 5
            max_total_gb = 1
        """
        settings = settings or {}
        root = settings.get("root_dir", DEFAULT_ROOT)
        if not isinstance(root, str):
            raise StorageConfigError(f"[storage] root_dir는 문자열이어야 합니다: {root!r}")
        max_file_mb = _positive_number(settings.get("max_file_mb", DEFAULT_MAX_FILE_MB), "max_file_mb")
        max_total_gb = _positive_number(settings.get("max_total_gb", DEFAULT_MAX_TOTAL_GB), "max_total_gb")
        return cls(root, max_file_bytes=int(max_file_mb * MB), max_total_bytes=int(max_total_gb * GIB))

    # ------------------------------------------------------------ 내부 도구

    def _resolve(self, rel_path: object) -> Path:
        """상대 경로를 실제 경로로 바꾼다. 저장 루트 밖이면 StoragePathError."""
        try:
            rel = require_rel_path(rel_path, "경로")
        except InvalidValueError as exc:
            raise StoragePathError(str(exc)) from exc
        root = self.root.resolve()
        target = (root / rel).resolve()  # 심볼릭 링크도 따라가서 최종 위치로 검사한다
        if not target.is_relative_to(root) or target == root:
            raise StoragePathError(f"저장 루트 밖을 가리키는 경로입니다: {rel!r}")
        return target

    def used_bytes(self) -> int:
        """저장 루트 아래 모든 파일 크기의 합."""
        total = 0
        for folder, _dirs, files in os.walk(self.root):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(folder, name))
                except OSError:  # 세는 사이에 지워진 파일
                    pass
        return total

    # ------------------------------------------------------------ 공개 함수

    def save(self, rel_path: str, data: bytes) -> SavedFile:
        """새 파일로 저장한다. 이미 있으면 FileAlreadyExistsError(덮어쓰지 않는다)."""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data는 bytes여야 합니다.")
        data = bytes(data)
        target = self._resolve(rel_path)
        size = len(data)
        if size > self.max_file_bytes:
            raise FileTooLargeError(
                f"파일이 너무 큽니다({size / MB:.1f}MB). 한 파일은 {self.max_file_bytes / MB:g}MB까지 저장할 수 있습니다."
            )
        if self.used_bytes() + size > self.max_total_bytes:
            raise StorageFullError("저장 공간 상한에 도달해 더 저장할 수 없습니다. 관리자에게 문의해 주세요.")

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _io_error(exc, "저장하지") from exc
        try:
            handle = open(target, "xb")  # 'x': 파일이 없을 때만 만든다(덮어쓰기 방지)
        except FileExistsError as exc:
            raise FileAlreadyExistsError(f"같은 경로에 파일이 이미 있어 덮어쓰지 않았습니다: {rel_path}") from exc
        except OSError as exc:
            raise _io_error(exc, "저장하지") from exc
        try:
            with handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException as exc:
            self._discard(target)  # 반쯤 쓴 파일을 남기지 않는다
            if isinstance(exc, OSError):
                raise _io_error(exc, "저장하지") from exc
            raise
        return SavedFile(rel_path=rel_path, size_bytes=size, sha256=sha256_of(data))

    def read(self, rel_path: str, *, expected_sha256: str | None = None) -> LoadedFile:
        """파일을 읽고 sha256을 다시 계산한다. 저장할 때와 다른지는 `LoadedFile.matches`로 본다."""
        target = self._resolve(rel_path)
        try:
            data = target.read_bytes()
        except (FileNotFoundError, IsADirectoryError) as exc:
            raise StoredFileNotFoundError(f"저장된 파일을 찾을 수 없습니다: {rel_path}") from exc
        except OSError as exc:
            raise _io_error(exc, "읽지") from exc
        return LoadedFile(rel_path=rel_path, data=data, sha256=sha256_of(data), expected_sha256=expected_sha256)

    def exists(self, rel_path: str) -> bool:
        try:
            return self._resolve(rel_path).is_file()
        except OSError as exc:
            raise _io_error(exc, "확인하지") from exc

    @staticmethod
    def _discard(target: Path) -> None:
        """저장에 실패한 파일을 지운다. 지우다 난 오류는 무시한다(원래 오류를 가리지 않도록)."""
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass

    def delete_case_dir(self, case_id: str) -> int:
        """케이스 폴더(`<case_id>/`)의 파일을 모두 지우고 폴더도 지운다. 지운 파일 수를 돌려준다(없으면 0).

        저장 루트 밖이나 저장 루트 자체는 지우지 않는다. 심볼릭 링크는 따라가지 않고 링크만 지운다.
        """
        target = self._resolve(_segment(case_id, "case_id"))
        if not target.exists():
            return 0
        if not target.is_dir():
            raise StoragePathError(f"케이스 폴더가 아닙니다: {case_id}")
        removed = 0
        try:
            for folder, dirs, files in os.walk(target, topdown=False):
                for name in files:
                    os.unlink(os.path.join(folder, name))
                    removed += 1
                for name in dirs:
                    path = os.path.join(folder, name)
                    if os.path.islink(path):
                        os.unlink(path)
                    else:
                        os.rmdir(path)
            target.rmdir()
        except OSError as exc:
            raise _io_error(exc, "지우지") from exc
        return removed

    def delete(self, rel_path: str) -> bool:
        """파일을 지운다. 지웠으면 True, 원래 없었으면 False. 비게 된 상위 폴더도 저장 루트 전까지 지운다."""
        target = self._resolve(rel_path)
        try:
            target.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise _io_error(exc, "지우지") from exc
        root = self.root.resolve()
        folder = target.parent
        while folder != root and folder.is_relative_to(root):
            try:
                folder.rmdir()  # 비어 있을 때만 지워진다
            except OSError:
                break
            folder = folder.parent
        return True
