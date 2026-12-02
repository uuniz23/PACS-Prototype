"""작업 이력(등록·상태 변경) 기록. 세션 상태에 쌓는 순수 함수 모음."""

from __future__ import annotations

from datetime import datetime

HISTORY_COLUMNS = ["timestamp", "user", "action", "accession_no", "detail"]


def make_event(user: str, action: str, accession_no: str, detail: str = "") -> dict:
    return {
        "timestamp": datetime.now(),
        "user": user,
        "action": action,
        "accession_no": accession_no,
        "detail": detail,
    }


def add_event(history: list[dict], event: dict) -> list[dict]:
    """최신 이력이 앞에 오도록 새 리스트를 돌려준다."""
    return [event, *history]
