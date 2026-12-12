"""메모 판 묶기 (순수 함수).

메모는 고치지 않고 새 판을 추가한다(`replaces_note_id`가 이전 판을 가리킨다).
이 파일은 같은 글의 판들을 묶어 "최신 판 + 이전 판 목록"으로 보여 준다.
streamlit, firebase_admin을 import하지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class NoteThread:
    """같은 글의 판 묶음. `versions`는 오래된 것부터 최신 순, `latest`는 마지막 판."""

    versions: tuple[Any, ...]

    @property
    def latest(self) -> Any:
        return self.versions[-1]

    @property
    def previous(self) -> tuple[Any, ...]:
        """이전 판들(최신 판 제외, 오래된 것부터)."""
        return self.versions[:-1]

    @property
    def edited(self) -> bool:
        return len(self.versions) > 1


def build_threads(notes: Iterable[Any]) -> list[NoteThread]:
    """글 목록(created_at 오름차순)을 판 묶음으로 만든다. 묶음은 처음 쓴 시간순으로 돌려준다.

    이전 판이 목록에 없으면(범위 밖 등) 그 글을 처음 판으로 본다. 같은 글을 두 번 대신한 갈래가 있으면
    각 갈래를 따로 둔다(최신 판이 둘이 되지 않도록 먼저 이어진 쪽만 잇고 나머지는 새 묶음).
    """
    ordered = list(notes)
    by_id = {n.note_id: n for n in ordered}
    chain_of: dict[str, list[Any]] = {}  # 판이 이어진 글: 마지막 판 note_id → 판 목록
    heads: list[list[Any]] = []
    for note in ordered:
        prev_id = note.replaces_note_id
        if prev_id is not None and prev_id in by_id and prev_id in chain_of:
            chain = chain_of.pop(prev_id)
            chain.append(note)
        else:
            chain = [note]
            heads.append(chain)
        chain_of[note.note_id] = chain
    return [NoteThread(tuple(chain)) for chain in heads]


def filter_threads(threads: Iterable[NoteThread], kinds: Iterable[str]) -> list[NoteThread]:
    wanted = set(kinds)
    return [t for t in threads if t.latest.kind in wanted]
