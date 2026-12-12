"""검토 메모 서비스.

- 메모는 고치지 않고 새 판을 추가한다(`replaces_note_id`). 화면에는 최신 판만 보이고 이전 판은 기록으로 남는다.
- 권한은 `note.write`(관리자, 내 담당 검토자, 본인이 등록한 케이스의 등록자). 맨 앞에서 `require()`로 검사한다.
- 재제출 보완 메모(`resubmit`)는 상태 변경 서비스가 `save_resubmit_note`로 남긴다.
이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from typing import Any

from app.core.notes import NoteThread, build_threads, filter_threads
from app.services.cases import get_visible_case
from app.services.permissions import CASE_VIEW, NOTE_WRITE, STATUS_RESUBMIT, require, uid_of
from app.services.repo import (
    NOTE_KIND_MEMO,
    NOTE_KIND_RESUBMIT,
    InvalidValueError,
    NoteRecord,
    Repo,
)

MAX_NOTE_CHARS = 2000
NOTE_KIND_LABELS = {NOTE_KIND_MEMO: "검토 메모", NOTE_KIND_RESUBMIT: "재제출 메모"}


class NoteError(Exception):
    """메모·리포트 요청이 거부된 이유. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def check_body(body: Any) -> str:
    """비어 있지 않고 MAX_NOTE_CHARS 이하여야 한다. 내용은 고치지 않고 그대로 돌려준다."""
    if not isinstance(body, str) or not body.strip():
        raise NoteError("메모 내용을 입력해 주세요.")
    if len(body) > MAX_NOTE_CHARS:
        raise NoteError(f"메모는 {MAX_NOTE_CHARS:,}자 이하로 써 주세요. (현재 {len(body):,}자)")
    return body


def _save(repo: Repo, case_id: str, body: str, author_uid: str, kind: str, replaces: str | None) -> NoteRecord:
    try:
        return repo.add_note(case_id=case_id, body=body, author_uid=author_uid, kind=kind, replaces_note_id=replaces)
    except InvalidValueError as exc:
        raise NoteError("고칠 메모를 찾을 수 없습니다. 같은 케이스의 같은 종류 메모만 고칠 수 있습니다.") from exc


def save_memo(repo: Repo, actor: Any, case_id: str, body: str, *, replaces_note_id: str | None = None) -> NoteRecord:
    """검토 메모를 저장한다. `replaces_note_id`를 주면 그 메모의 새 판으로 저장한다(이전 판은 그대로 남는다)."""
    case = get_visible_case(repo, actor, case_id)
    require(actor, NOTE_WRITE, case)
    check_body(body)
    return _save(repo, case.case_id, body, uid_of(actor), NOTE_KIND_MEMO, replaces_note_id)


def save_resubmit_note(repo: Repo, actor: Any, case_id: str, body: str) -> NoteRecord:
    """재제출 보완 메모(종류 resubmit). 재제출 권한(보완 필요 케이스의 등록자)을 검사한다."""
    case = get_visible_case(repo, actor, case_id)
    require(actor, STATUS_RESUBMIT, case)
    check_body(body)
    return _save(repo, case.case_id, body, uid_of(actor), NOTE_KIND_RESUBMIT, None)


def list_memo_threads(repo: Repo, actor: Any, case_id: str) -> list[NoteThread]:
    """메모·재제출 메모를 시간순(처음 쓴 순)으로. 각 묶음은 최신 판과 이전 판을 가진다."""
    case = get_visible_case(repo, actor, case_id)
    require(actor, CASE_VIEW, case)
    threads = build_threads(repo.list_notes(case.case_id))
    return filter_threads(threads, (NOTE_KIND_MEMO, NOTE_KIND_RESUBMIT))


def author_emails(repo: Repo, notes: list[NoteRecord]) -> dict[str, str]:
    """작성자 이메일 {uid: email}. 목록에 나오는 사람만 한 명씩 읽는다."""
    emails: dict[str, str] = {}
    for uid in sorted({n.author_uid for n in notes}):
        user = repo.get_user(uid)
        if user is not None:
            emails[uid] = user.email
    return emails
