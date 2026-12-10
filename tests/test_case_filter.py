"""app.core.case_filter 테스트 (순수 함수, 저장소 없이)."""

from dataclasses import dataclass
from datetime import date, datetime, timezone

import pytest

from app.core.case_filter import UNASSIGNED, CaseFilterError, filter_cases, registered_on


@dataclass
class C:
    case_id: str
    exam_type: str
    assignee_uid: str | None
    created_at: datetime


def utc(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


CASES = [
    C("c1", "chest_xray_pa", None, utc(2026, 12, 1)),
    C("c2", "chest_xray_ap", "r1", utc(2026, 12, 2)),
    C("c3", "chest_xray_pa", "r2", utc(2026, 12, 3)),
    C("c4", "chest_xray_pa", "r1", utc(2026, 12, 4)),
]


def ids(cases):
    return [c.case_id for c in cases]


def test_조건이_없으면_그대로_원래_순서():
    assert ids(filter_cases(CASES)) == ["c1", "c2", "c3", "c4"]


def test_검사_구분():
    assert ids(filter_cases(CASES, exam_type="chest_xray_pa")) == ["c1", "c3", "c4"]


def test_담당자():
    assert ids(filter_cases(CASES, assignee="r1")) == ["c2", "c4"]
    assert ids(filter_cases(CASES, assignee=UNASSIGNED)) == ["c1"]
    assert filter_cases(CASES, assignee="nobody") == []


def test_등록일_기간은_양_끝을_포함한다():
    assert ids(filter_cases(CASES, date_from=date(2026, 12, 2), date_to=date(2026, 12, 3))) == ["c2", "c3"]
    assert ids(filter_cases(CASES, date_from=date(2026, 12, 3))) == ["c3", "c4"]
    assert ids(filter_cases(CASES, date_to=date(2026, 12, 1))) == ["c1"]


def test_조건을_함께_쓰면_모두_만족하는_것만():
    got = filter_cases(CASES, exam_type="chest_xray_pa", assignee="r1", date_from=date(2026, 12, 1))
    assert ids(got) == ["c4"]


def test_등록일은_한국_시간_날짜로_본다():
    # UTC 12월 4일 20시 = 한국 12월 5일 05시
    late = C("late", "chest_xray_pa", None, datetime(2026, 12, 4, 20, tzinfo=timezone.utc))
    assert registered_on(late) == date(2026, 12, 5)
    assert ids(filter_cases([late], date_from=date(2026, 12, 5), date_to=date(2026, 12, 5))) == ["late"]
    assert filter_cases([late], date_to=date(2026, 12, 4)) == []


def test_시간대가_없는_시각은_UTC로_본다():
    naive = C("n", "t", None, datetime(2026, 12, 4, 20))
    assert registered_on(naive) == date(2026, 12, 5)


def test_시작일이_종료일보다_늦으면_오류():
    with pytest.raises(CaseFilterError):
        filter_cases(CASES, date_from=date(2026, 12, 3), date_to=date(2026, 12, 2))


@pytest.mark.parametrize("bad", ["2026-12-01", datetime(2026, 12, 1), 20261201])
def test_날짜가_아니면_오류(bad):
    with pytest.raises(CaseFilterError):
        filter_cases(CASES, date_from=bad)


def test_입력_목록을_바꾸지_않는다():
    before = list(CASES)
    filter_cases(CASES, exam_type="chest_xray_ap")
    assert CASES == before
