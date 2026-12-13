"""권한 규칙 테스트: design.md 6절 역할별 권한표의 모든 칸을 확인한다.

케이스는 세 가지 경우로 나눠 본다.
    mine_assigned    로그인한 사람이 담당자인 케이스
    mine_registered  로그인한 사람이 등록한 케이스
    others           담당자도 등록자도 아닌 케이스
"""

import pytest

from app.services.permissions import (
    ACTION_LABELS,
    AI_INFER,
    ANNOTATION_EDIT,
    CASE_ASSIGN,
    CASE_CREATE,
    CASE_REOPEN,
    CASE_VIEW,
    IMAGE_UPLOAD,
    NOTE_WRITE,
    RUN_EXECUTE,
    STATUS_CHANGE,
    STATUS_RESUBMIT,
    USER_MANAGE,
    CASE_DELETE,
    IMAGE_RECHECK,
    PermissionDenied,
    can,
    list_scope,
    require,
)
from app.services.repo import STATUS_IN_REVIEW, STATUS_NEEDS_REVISION, CaseRecord
from tests.fakes.memory_repo import InMemoryRepo

ME = "u-me"


def user(role):
    return {"uid": ME, "email": "me@example.com", "role": role}


def case(*, assignee=None, registrant="u-other", status=STATUS_IN_REVIEW):
    return {"assignee_uid": assignee, "registrant_uid": registrant, "status": status}


ASSIGNED = case(assignee=ME)
REGISTERED = case(registrant=ME)
OTHERS = case(assignee="u-x", registrant="u-y")
REVISION_MINE = case(registrant=ME, status=STATUS_NEEDS_REVISION)
REVISION_OTHERS = case(registrant="u-y", status=STATUS_NEEDS_REVISION)

CASE_ACTIONS = [
    CASE_VIEW, IMAGE_UPLOAD, RUN_EXECUTE, AI_INFER, ANNOTATION_EDIT,
    STATUS_CHANGE, STATUS_RESUBMIT, NOTE_WRITE, CASE_ASSIGN, CASE_REOPEN,
]

# (동작, 케이스) → 역할별 기대값. design.md 6절 표를 그대로 옮겼다.
#                                         관리자  검토자  등록자
TABLE = [
    # 케이스 등록: 가능 / 불가 / 가능
    (CASE_CREATE, None,                    True,  False, True),
    # 목록 조회: 가능 / 본인 담당만 / 직접 등록한 것만
    (CASE_VIEW, ASSIGNED,                  True,  True,  False),
    (CASE_VIEW, REGISTERED,                True,  False, True),
    (CASE_VIEW, OTHERS,                    True,  False, False),
    # 영상 업로드: 가능 / 내 담당만 / 본인이 등록한 것만
    (IMAGE_UPLOAD, ASSIGNED,               True,  True,  False),
    (IMAGE_UPLOAD, REGISTERED,             True,  False, True),
    (IMAGE_UPLOAD, OTHERS,                 True,  False, False),
    # 처리 실행: 가능 / 내 담당만 / 불가
    (RUN_EXECUTE, ASSIGNED,                True,  True,  False),
    (RUN_EXECUTE, REGISTERED,              True,  False, False),
    (RUN_EXECUTE, OTHERS,                  True,  False, False),
    # AI 추론 실행: 처리 실행과 같다
    (AI_INFER, ASSIGNED,                   True,  True,  False),
    (AI_INFER, REGISTERED,                 True,  False, False),
    (AI_INFER, OTHERS,                     True,  False, False),
    # 박스 추가·수정: 가능 / 내 담당만 / 불가
    (ANNOTATION_EDIT, ASSIGNED,            True,  True,  False),
    (ANNOTATION_EDIT, REGISTERED,          True,  False, False),
    (ANNOTATION_EDIT, OTHERS,              True,  False, False),
    # 상태 변경(검토 시작·완료·보완 요청): 가능 / 내 담당만 / 불가
    (STATUS_CHANGE, ASSIGNED,              True,  True,  False),
    (STATUS_CHANGE, REGISTERED,            True,  False, False),
    (STATUS_CHANGE, OTHERS,                True,  False, False),
    # 상태 변경 중 재제출: 등록자는 보완 필요인 내 케이스만
    (STATUS_RESUBMIT, REVISION_MINE,       True,  False, True),
    (STATUS_RESUBMIT, REVISION_OTHERS,     True,  False, False),
    (STATUS_RESUBMIT, REGISTERED,          True,  False, False),  # 보완 필요가 아님
    (STATUS_RESUBMIT, ASSIGNED,            True,  False, False),
    # 메모 작성: 가능 / 내 담당만 / 가능(본인이 등록한 케이스)
    (NOTE_WRITE, ASSIGNED,                 True,  True,  False),
    (NOTE_WRITE, REGISTERED,               True,  False, True),
    (NOTE_WRITE, OTHERS,                   True,  False, False),
    # 담당 배정: 관리자만
    (CASE_ASSIGN, ASSIGNED,                True,  False, False),
    (CASE_ASSIGN, REGISTERED,              True,  False, False),
    (CASE_ASSIGN, OTHERS,                  True,  False, False),
    # 재열기: 관리자만
    (CASE_REOPEN, ASSIGNED,                True,  False, False),
    (CASE_REOPEN, REGISTERED,              True,  False, False),
    (CASE_REOPEN, OTHERS,                  True,  False, False),
    # 역할 지정: 관리자만
    (USER_MANAGE, None,                    True,  False, False),
    # 케이스 삭제: 관리자만 (자기가 등록했거나 담당이어도 불가)
    (CASE_DELETE, None,                    True,  False, False),
    (CASE_DELETE, ASSIGNED,                True,  False, False),
    (CASE_DELETE, REGISTERED,              True,  False, False),
    (CASE_DELETE, OTHERS,                  True,  False, False),
    # 영상 다시 점검: 관리자만
    (IMAGE_RECHECK, None,                  True,  False, False),
]


def _cases():
    for action, target, admin, reviewer, uploader in TABLE:
        for role, expected in (("admin", admin), ("reviewer", reviewer), ("uploader", uploader)):
            yield pytest.param(role, action, target, expected, id=f"{action}-{role}-{_name(target)}")


def _name(target):
    for name, value in [("assigned", ASSIGNED), ("registered", REGISTERED), ("others", OTHERS),
                        ("revision_mine", REVISION_MINE), ("revision_others", REVISION_OTHERS)]:
        if target is value:
            return name
    return "none"


@pytest.mark.parametrize("role,action,target,expected", list(_cases()))
def test_권한표의_모든_칸(role, action, target, expected):
    assert can(user(role), action, target) is expected


def test_표가_모든_동작을_다룬다():
    assert {row[0] for row in TABLE} == set(ACTION_LABELS)


# ---------------------------------------------------------------- 역할이 없거나 이상한 경우


@pytest.mark.parametrize("role", [None, "", "superuser", "Admin"])
@pytest.mark.parametrize("action", list(ACTION_LABELS))
def test_역할이_없거나_모르는_값이면_모두_불가(role, action):
    assert can(user(role), action, ASSIGNED | {"registrant_uid": ME}) is False


@pytest.mark.parametrize("action", list(ACTION_LABELS))
def test_로그인하지_않았으면_모두_불가(action):
    assert can(None, action, ASSIGNED) is False


def test_uid가_없으면_불가():
    assert can({"role": "admin"}, CASE_CREATE) is False


def test_모르는_동작은_오류():
    with pytest.raises(ValueError):
        can(user("admin"), "case.unknown")


# ---------------------------------------------------------------- 케이스 없이 부른 경우


@pytest.mark.parametrize("action", [a for a in CASE_ACTIONS if a != CASE_VIEW])
@pytest.mark.parametrize("role", ["admin", "reviewer", "uploader"])
def test_케이스가_필요한_동작을_케이스_없이_부르면_불가(role, action):
    assert can(user(role), action, None) is False


@pytest.mark.parametrize("role", ["admin", "reviewer", "uploader"])
def test_케이스_없이_보기는_목록_화면_열기를_뜻한다(role):
    assert can(user(role), CASE_VIEW) is True


def test_담당자가_없는_케이스는_검토자가_볼_수_없다():
    assert can(user("reviewer"), CASE_VIEW, case(assignee=None)) is False


# ---------------------------------------------------------------- require, list_scope, 레코드


def test_require는_가능하면_조용히_통과():
    require(user("reviewer"), RUN_EXECUTE, ASSIGNED)


def test_require는_불가하면_PermissionDenied():
    with pytest.raises(PermissionDenied) as info:
        require(user("uploader"), RUN_EXECUTE, REGISTERED)
    assert info.value.action == RUN_EXECUTE
    assert "처리 실행" in info.value.message


def test_역할이_없을_때의_안내문():
    with pytest.raises(PermissionDenied) as info:
        require(user(None), CASE_CREATE)
    assert "역할이 지정되지 않아" in info.value.message


def test_list_scope():
    assert list_scope(user("admin")) == {}
    assert list_scope(user("reviewer")) == {"assignee_uid": ME}
    assert list_scope(user("uploader")) == {"registrant_uid": ME}
    with pytest.raises(PermissionDenied):
        list_scope(user(None))


def test_list_scope로_거른_목록은_can과_같다():
    repo = InMemoryRepo()
    mine = repo.create_case(exam_type="chest_xray", registrant_uid=ME)
    repo.create_case(exam_type="chest_xray", registrant_uid="u-other")
    for role in ("admin", "uploader"):
        listed = repo.list_cases(**list_scope(user(role)))
        assert all(can(user(role), CASE_VIEW, c) for c in listed)
    assert [c.case_id for c in repo.list_cases(**list_scope(user("uploader")))] == [mine.case_id]


def test_레코드_객체도_받는다():
    repo = InMemoryRepo()
    record: CaseRecord = repo.create_case(exam_type="chest_xray", registrant_uid=ME)
    me = repo.put_user(ME, "me@example.com", "uploader")
    assert can(me, IMAGE_UPLOAD, record) is True
    assert can(me, RUN_EXECUTE, record) is False
