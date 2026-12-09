"""케이스 목록 거르기 (순수 함수).

`repo.list_cases()`는 상태·담당자·등록자 조건만 지원한다. 검사 구분, 담당자(화면에서 고른 값),
등록일 기간은 받아온 목록(최대 100건)을 이 함수로 거른다.

- streamlit, firebase_admin을 import하지 않는다(design.md 2절).
- 케이스는 속성(`exam_type`, `assignee_uid`, `created_at`)이 있는 객체면 된다(CaseRecord 등).
- 등록일은 한국 시간(KST) 날짜로 본다. 저장된 시각은 UTC라서 오전 9시 전에 등록한 케이스는
  UTC로는 전날이다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from typing import Any, TypeVar

KST = timezone(timedelta(hours=9), "KST")

# 담당자 조건에 이 값을 주면 "아직 담당자가 없는 케이스"만 남긴다.
UNASSIGNED = "__unassigned__"

T = TypeVar("T")


class CaseFilterError(ValueError):
    """거르기 조건이 잘못되었다. `message`는 화면에 그대로 보여 줄 수 있는 문장이다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def registered_on(case: Any, tz: timezone = KST) -> date:
    """케이스 등록일(그 시간대의 날짜)."""
    created: datetime = case.created_at
    if created.tzinfo is None:  # 저장소는 항상 UTC를 주지만, 시간대가 빠진 값도 UTC로 본다
        created = created.replace(tzinfo=timezone.utc)
    return created.astimezone(tz).date()


def _check_date(value: object, name: str) -> None:
    # datetime은 date의 하위 클래스라 따로 막는다(시각이 섞이면 기간 비교가 헷갈린다).
    if value is not None and (not isinstance(value, date) or isinstance(value, datetime)):
        raise CaseFilterError(f"{name}은(는) 날짜여야 합니다: {value!r}")


def filter_cases(
    cases: Iterable[T],
    *,
    exam_type: str | None = None,
    assignee: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: timezone = KST,
) -> list[T]:
    """조건을 모두 만족하는 케이스만 원래 순서대로 돌려준다. None인 조건은 보지 않는다.

    - exam_type: 검사 구분이 같은 것
    - assignee: 담당자 uid가 같은 것. `UNASSIGNED`면 담당자가 없는 것
    - date_from, date_to: 등록일(그 시간대 날짜)이 이 기간 안인 것. 양 끝 날짜를 포함한다
    """
    _check_date(date_from, "시작일")
    _check_date(date_to, "종료일")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise CaseFilterError("등록일 기간의 시작일이 종료일보다 늦습니다.")

    out = []
    for case in cases:
        if exam_type is not None and case.exam_type != exam_type:
            continue
        if assignee is not None:
            if assignee == UNASSIGNED:
                if case.assignee_uid is not None:
                    continue
            elif case.assignee_uid != assignee:
                continue
        if date_from is not None or date_to is not None:
            day = registered_on(case, tz)
            if date_from is not None and day < date_from:
                continue
            if date_to is not None and day > date_to:
                continue
        out.append(case)
    return out
