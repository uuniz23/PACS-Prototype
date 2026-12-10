"""app.services.cases 테스트: 역할별 등록 허용·거부, 역할별 목록 범위, ID 찾기. InMemoryRepo를 쓴다."""

import pytest

from app.services.cases import (
    EXAM_TYPES,
    STATUS_LABELS,
    CaseError,
    assignee_candidates,
    exam_label,
    find_case,
    get_visible_case,
    list_visible_cases,
    people_emails,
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


# ---------------------------------------------------------------- 사용자 정보 (이메일, 담당자 후보)


@pytest.fixture
def users(repo):
    for uid, role in [("a1", "admin"), ("r1", "reviewer"), ("r2", "reviewer"), ("u1", "uploader"), ("u2", "uploader")]:
        repo.put_user(uid, f"{uid}@example.com", role)


class CountingRepo(InMemoryRepo):
    def __init__(self):
        super().__init__()
        self.list_users_calls = 0

    def list_users(self, **kwargs):
        self.list_users_calls += 1
        return super().list_users(**kwargs)


def test_이메일은_보이는_케이스의_사람만_돌려준다(repo, cases, users):
    # u1의 케이스: c1(r1 담당), c2(미배정). r2·u2는 u1과 관계없는 사람이다.
    visible = list_visible_cases(repo, UPLOADER)
    assert people_emails(repo, UPLOADER, visible) == {"u1": "u1@example.com", "r1": "r1@example.com"}


def test_볼_수_없는_케이스가_섞여도_그_사람의_이메일은_주지_않는다(repo, cases, users):
    current = [repo.get_case(c.case_id) for c in cases]  # 배정 후 상태로 다시 읽음. c3: u2 등록, r2 담당
    assert people_emails(repo, UPLOADER, current) == {"u1": "u1@example.com", "r1": "r1@example.com"}


def test_관리자는_모든_케이스의_사람_이메일을_받는다(repo, cases, users):
    emails = people_emails(repo, ADMIN, list_visible_cases(repo, ADMIN))
    assert set(emails) == {"u1", "u2", "r1", "r2"}


def test_사용자_문서가_없는_사람은_빠진다(repo, cases):
    assert people_emails(repo, ADMIN, list_visible_cases(repo, ADMIN)) == {}


def test_이메일을_읽을_때_전체_사용자_목록을_읽지_않는다(cases):
    counting = CountingRepo()
    c = register_case(counting, UPLOADER, exam_type=PA)
    people_emails(counting, UPLOADER, [c])
    assert counting.list_users_calls == 0


def test_역할이_없으면_이메일도_못_받는다(repo, cases, users):
    with pytest.raises(PermissionDenied):
        people_emails(repo, NO_ROLE, list(cases))


def test_담당자_후보는_관리자만_전체_검토자를_받는다(repo, users):
    assert [u.uid for u in assignee_candidates(repo, ADMIN)] == ["r1", "r2"]


@pytest.mark.parametrize("actor", [REVIEWER, UPLOADER, NO_ROLE, None])
def test_관리자가_아니면_담당자_후보를_못_본다(repo, users, actor):
    with pytest.raises(PermissionDenied):
        assignee_candidates(repo, actor)
