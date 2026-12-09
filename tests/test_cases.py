"""app.services.cases 테스트: 역할별 등록 허용·거부, 역할별 목록 범위, ID 찾기. InMemoryRepo를 쓴다."""

import pytest

from app.services.cases import (
    EXAM_TYPES,
    STATUS_LABELS,
    CaseError,
    exam_label,
    find_case,
    get_visible_case,
    list_visible_cases,
    register_case,
)
from app.services.permissions import PermissionDenied
from app.services.repo import STATUS_ASSIGNED, STATUS_RECEIVED, STATUSES
from tests.fakes.memory_repo import InMemoryRepo

ADMIN = {"uid": "a1", "role": "admin"}
REVIEWER = {"uid": "r1", "role": "reviewer"}
OTHER_REVIEWER = {"uid": "r2", "role": "reviewer"}
UPLOADER = {"uid": "u1", "role": "uploader"}
OTHER_UPLOADER = {"uid": "u2", "role": "uploader"}
NO_ROLE = {"uid": "x1", "role": None}
PA = "chest_xray_pa"


@pytest.fixture
def repo():
    return InMemoryRepo()


def assign(repo, case, reviewer_uid):
    return repo.change_status(
        case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a1", event="assign", assignee_uid=reviewer_uid
    )


# ---------------------------------------------------------------- 등록


@pytest.mark.parametrize("actor", [ADMIN, UPLOADER])
def test_관리자와_등록자는_등록할_수_있다(repo, actor):
    case = register_case(repo, actor, exam_type=PA)
    assert case.status == STATUS_RECEIVED  # 최초 상태 = 접수
    assert case.registrant_uid == actor["uid"]
    assert case.assignee_uid is None  # 담당자는 받지 않는다
    assert case.case_id  # Repo가 자동으로 만든 ID
    history = repo.list_history(case.case_id)
    assert [(h.event, h.actor_uid) for h in history] == [("register", actor["uid"])]


@pytest.mark.parametrize("actor", [REVIEWER, NO_ROLE, None, {}])
def test_검토자와_역할_없는_사용자는_등록이_막히고_아무것도_남지_않는다(repo, actor):
    with pytest.raises(PermissionDenied):
        register_case(repo, actor, exam_type=PA)
    assert repo.list_cases() == []


@pytest.mark.parametrize("exam_type", [None, "", "   "])
def test_검사_구분이_비어_있으면_거부(repo, exam_type):
    with pytest.raises(CaseError, match="검사 구분"):
        register_case(repo, UPLOADER, exam_type=exam_type)
    assert repo.list_cases() == []


def test_모르는_검사_구분은_거부(repo):
    with pytest.raises(CaseError):
        register_case(repo, UPLOADER, exam_type="brain_mri")


def test_권한_검사가_입력_검사보다_먼저다(repo):
    with pytest.raises(PermissionDenied):
        register_case(repo, REVIEWER, exam_type="")


def test_화면용_이름():
    assert set(STATUS_LABELS) == set(STATUSES)
    assert exam_label(PA) == EXAM_TYPES[PA]
    assert exam_label("chest_xray") == "chest_xray"  # 모르는 값은 그대로


# ---------------------------------------------------------------- 목록 범위


@pytest.fixture
def cases(repo):
    """u1이 2건(c1은 r1 담당), u2가 1건(r2 담당) 등록."""
    c1 = register_case(repo, UPLOADER, exam_type=PA)
    c2 = register_case(repo, UPLOADER, exam_type="chest_xray_ap")
    c3 = register_case(repo, OTHER_UPLOADER, exam_type=PA)
    assign(repo, c1, "r1")
    assign(repo, c3, "r2")
    return c1, c2, c3


def ids(records):
    return {c.case_id for c in records}


def test_역할마다_보이는_범위가_다르다(repo, cases):
    c1, c2, c3 = cases
    assert ids(list_visible_cases(repo, ADMIN)) == {c1.case_id, c2.case_id, c3.case_id}
    assert ids(list_visible_cases(repo, REVIEWER)) == {c1.case_id}
    assert ids(list_visible_cases(repo, OTHER_REVIEWER)) == {c3.case_id}
    assert ids(list_visible_cases(repo, UPLOADER)) == {c1.case_id, c2.case_id}
    assert ids(list_visible_cases(repo, OTHER_UPLOADER)) == {c3.case_id}


def test_상태_필터는_범위_안에서_적용된다(repo, cases):
    c1, c2, c3 = cases
    assert ids(list_visible_cases(repo, UPLOADER, status=STATUS_RECEIVED)) == {c2.case_id}
    assert ids(list_visible_cases(repo, UPLOADER, status=STATUS_ASSIGNED)) == {c1.case_id}
    assert ids(list_visible_cases(repo, ADMIN, status=STATUS_ASSIGNED)) == {c1.case_id, c3.case_id}


def test_목록은_limit을_지킨다(repo, cases):
    assert len(list_visible_cases(repo, ADMIN, limit=2)) == 2


def test_모르는_상태는_거부(repo):
    with pytest.raises(CaseError):
        list_visible_cases(repo, ADMIN, status="접수")


@pytest.mark.parametrize("actor", [NO_ROLE, None])
def test_역할이_없으면_목록을_볼_수_없다(repo, cases, actor):
    with pytest.raises(PermissionDenied):
        list_visible_cases(repo, actor)


# ---------------------------------------------------------------- ID로 찾기


def test_볼_수_있는_케이스는_ID로_찾는다(repo, cases):
    c1, _, _ = cases
    assert find_case(repo, REVIEWER, c1.case_id) == repo.get_case(c1.case_id)
    assert find_case(repo, UPLOADER, f"  {c1.case_id}  ") is not None  # 앞뒤 공백은 무시


def test_볼_권한이_없는_케이스는_ID를_알아도_거부(repo, cases):
    _, c2, c3 = cases
    with pytest.raises(PermissionDenied):
        find_case(repo, REVIEWER, c3.case_id)  # 다른 검토자 담당
    with pytest.raises(PermissionDenied):
        find_case(repo, OTHER_UPLOADER, c2.case_id)  # 다른 등록자의 케이스


@pytest.mark.parametrize("case_id", ["nope", "a/b", "..", "x" * 2000])
def test_없는_ID는_None(repo, cases, case_id):
    assert find_case(repo, ADMIN, case_id) is None
    with pytest.raises(CaseError):
        get_visible_case(repo, ADMIN, case_id)


@pytest.mark.parametrize("case_id", ["", "   ", None])
def test_빈_ID는_입력_오류(repo, case_id):
    with pytest.raises(CaseError):
        find_case(repo, ADMIN, case_id)


def test_역할이_없으면_ID로도_찾을_수_없다(repo, cases):
    with pytest.raises(PermissionDenied):
        find_case(repo, NO_ROLE, cases[0].case_id)
