"""관리자 전용 케이스 삭제와 삭제 기록 (design.md 6절 권한표 "케이스 삭제: 관리자만").

    delete_case(repo, storage, actor, case_id, confirm_id=..., reason=...)  케이스를 통째로 지운다
    list_deletions(repo, actor)                                              누가 언제 무엇을 지웠나

- 케이스를 지우면 딸린 영상·박스·측정·처리/AI 기록·메모·리포트·상태 이력과 영상 파일(케이스 폴더)이 모두 지워진다.
  되돌릴 수 없으므로 화면은 케이스 ID를 다시 입력해야 지울 수 있게 하고, 사유를 받아 삭제 기록(`deletions`)에 남긴다.
- 상태 이력을 한 줄씩 지우는 기능은 두지 않는다. 이력은 누가 무엇을 했는지 남기는 기록이기 때문이다.
- 순서: 권한 → 확인 ID·사유 검사 → Firestore 문서 삭제 → 파일 삭제 → 삭제 기록.
  파일 삭제가 실패해도(이미 없음 등) 문서는 지워졌으므로 기록은 남기고 화면에 안내한다.
- 이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.permissions import CASE_DELETE, require, uid_of
from app.services.repo import DEFAULT_LIST_LIMIT, DeletionRecord, NotFoundError, Repo, is_valid_id
from app.services.storage import FileStorage, StorageError

MAX_REASON_CHARS = 500


class CaseAdminError(Exception):
    """삭제가 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class DeleteResult:
    record: DeletionRecord  # 남긴 삭제 기록(지운 문서·파일 수 포함)
    file_error: str | None = None  # 파일을 지우다 난 문제(문서는 이미 지워짐)


def _clean(text: Any) -> str:
    return text.strip() if isinstance(text, str) else ""


def delete_case(
    repo: Repo,
    storage: FileStorage,
    actor: Any,
    case_id: str,
    *,
    confirm_id: str,
    reason: str,
) -> DeleteResult:
    """케이스를 딸린 기록·파일과 함께 지우고 삭제 기록을 남긴다. 관리자만 할 수 있다."""
    require(actor, CASE_DELETE)
    case_id = _clean(case_id)
    case = repo.get_case(case_id) if is_valid_id(case_id) else None
    if case is None:
        raise CaseAdminError("케이스를 찾을 수 없습니다.")
    if _clean(confirm_id) != case.case_id:
        raise CaseAdminError("확인을 위해 지울 케이스 ID를 정확히 입력해 주세요.")
    reason = _clean(reason)
    if not reason:
        raise CaseAdminError("삭제 사유를 적어 주세요.")
    if len(reason) > MAX_REASON_CHARS:
        raise CaseAdminError(f"삭제 사유는 {MAX_REASON_CHARS}자 이하로 적어 주세요.")

    try:
        counts = repo.delete_case(case.case_id)
    except NotFoundError as err:  # 그사이 다른 관리자가 먼저 지웠다
        raise CaseAdminError("이미 삭제된 케이스입니다. 새로고침해 주세요.") from err

    file_error = None
    try:
        files = storage.delete_case_dir(case.case_id)
    except StorageError as err:
        files, file_error = 0, err.message

    record = repo.add_deletion(
        case_id=case.case_id,
        exam_type=case.exam_type,
        status=case.status,
        registrant_uid=case.registrant_uid,
        reason=reason,
        counts={**counts, "files": files},
        actor_uid=uid_of(actor),
    )
    return DeleteResult(record=record, file_error=file_error)


def list_deletions(repo: Repo, actor: Any, *, limit: int = DEFAULT_LIST_LIMIT) -> list[DeletionRecord]:
    """삭제 기록(최신이 먼저). 관리자만 볼 수 있다."""
    require(actor, CASE_DELETE)
    return repo.list_deletions(limit=limit)
