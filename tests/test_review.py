"""검토 상태 변경·이력 조회 서비스 테스트 (InMemoryRepo).

화면에서 버튼을 숨기는 것과 별개로, 서비스 함수를 직접 불러도 권한 없는 역할은 막히는지 확인한다.
"""

from __future__ import annotations

import dataclasses

import pytest

from app.core.state_machine import (
    ASSIGN,
    COMPLETE,
    REOPEN,
    REQUEST_REVISION,
    RESUBMIT,
    START_REVIEW,
    TransitionError,
)
from app.services.permissions import PermissionDenied
from app.services.repo import (
    NOTE_KIND_REPORT,
    NOTE_KIND_RESUBMIT,
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_RECEIVED,
    VERDICT_NORMAL,
    VERDICT_SUSPECT,
)
from app.services.review import (
    CONFLICT_MESSAGE,
    ReviewConflictError,
    ReviewError,
    allowed_actions,
    case_history,
    change_case_status,
)
from tests.fakes.memory_repo import InMemoryRepo

SHA = "c" * 64

ADMIN = {"uid": "adm", "role": "admin"}
RV1 = {"uid": "rv1", "role": "reviewer"}  # 담당 검토자
RV2 = {"uid": "rv2", "role": "reviewer"}  # 담당이 아닌 검토자
UP = {"uid": "up1", "role": "uploader"}  # 그 케이스의 등록자
UP2 = {"uid": "up2", "role": "uploader"}  # 다른 등록자
NO_ROLE = {"uid": "nobody", "role": None}


@pytest.fixture
def repo():
    r = InMemoryRepo()
    r.put_user("adm", "adm@example.com", "admin")
    r.put_user("rv1", "rv1@example.com", "reviewer")
    r.put_user("rv2", "rv2@example.com", "reviewer")
    r.put_user("up1", "up1@example.com", "uploader")
    r.put_user("up2", "up2@example.com", "uploader")
    return r


def add_image(repo, case_id):
    return repo.add_image(
        case_id=case_id, rel_path=f"{case_id}/i/original.dcm", fmt="dicom", size_bytes=10, sha256=SHA, uploader_uid="up1"
    )


def write_report(repo, case_id, verdict=VERDICT_NORMAL):
    """리포트를 저장한다(리포트 서비스처럼 판정은 meta["verdict"]). 이미 있으면 최신 판을 대신하는 새 판으로.

    완료하면 최신 판의 판정이 케이스 판정이 된다.
    """
    reports = [n for n in repo.list_notes(case_id) if n.kind == NOTE_KIND_REPORT]
    replaced = {n.replaces_note_id for n in reports}
    latest = [n for n in reports if n.note_id not in replaced]
    return repo.add_note(
        case_id=case_id, body="# 리포트", author_uid="rv1", kind=NOTE_KIND_REPORT,
        replaces_note_id=latest[-1].note_id if latest else None, meta={"verdict": verdict},
    )


def complete(repo, actor, case_id, verdict=None):
    """완료 처리. `verdict`를 주면 그 판정으로 리포트를 새 판으로 저장한 뒤 완료한다."""
    if verdict is not None:
        write_report(repo, case_id, verdict)
    return change_case_status(repo, actor, case_id, COMPLETE)


def resubmit_notes(repo, case_id):
    return [n for n in repo.list_notes(case_id) if n.kind == NOTE_KIND_RESUBMIT]


@pytest.fixture
def case(repo):
    """등록자 up1이 등록하고 영상 1장과 리포트가 있는 접수 상태 케이스."""
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid="up1")
    add_image(repo, c.case_id)
    write_report(repo, c.case_id)
    return c


def go(repo, case_id, *steps):
    """(실행자, 동작, 입력) 차례로 실행하고 마지막 케이스를 돌려준다."""
    out = None
    for actor, action, kwargs in steps:
        if action == COMPLETE:  # 완료 단계의 {"verdict": v}는 "그 판정으로 리포트를 저장해 둔다"는 뜻
            out = complete(repo, actor, case_id, **kwargs)
        else:
            out = change_case_status(repo, actor, case_id, action, **kwargs)
    return out


ASSIGN_STEP = (ADMIN, ASSIGN, {"assignee_uid": "rv1"})
START_STEP = (RV1, START_REVIEW, {})
COMPLETE_STEP = (RV1, COMPLETE, {"verdict": VERDICT_NORMAL})


def at_status(repo, case, status):
    """케이스를 원하는 상태까지 규칙대로 옮긴다(담당 rv1)."""
    path = {
        STATUS_RECEIVED: [],
        STATUS_ASSIGNED: [ASSIGN_STEP],
        STATUS_IN_REVIEW: [ASSIGN_STEP, START_STEP],
        STATUS_NEEDS_REVISION: [ASSIGN_STEP, START_STEP, (RV1, REQUEST_REVISION, {"reason": "r"})],
        STATUS_COMPLETED: [ASSIGN_STEP, START_STEP, COMPLETE_STEP],
    }[status]
    go(repo, case.case_id, *path)
    return repo.get_case(case.case_id)


# ---------------------------------------------------------------- 정상 흐름


def test_접수부터_완료까지_상태와_history가_함께_남는다(repo, case):
    out = go(repo, case.case_id, ASSIGN_STEP, START_STEP, COMPLETE_STEP)
    assert out.status == STATUS_COMPLETED and out.assignee_uid == "rv1" and out.verdict == VERDICT_NORMAL
    assert repo.get_case(case.case_id) == out
    history = repo.list_history(case.case_id)
    assert [(h.event, h.from_status, h.to_status, h.actor_uid) for h in history] == [
        ("register", None, STATUS_RECEIVED, "up1"),
        ("assign", STATUS_RECEIVED, STATUS_ASSIGNED, "adm"),
        ("start_review", STATUS_ASSIGNED, STATUS_IN_REVIEW, "rv1"),
        ("complete", STATUS_IN_REVIEW, STATUS_COMPLETED, "rv1"),
    ]
    assert history[-1].verdict == VERDICT_NORMAL
    assert [h.verdict for h in history[:-1]] == [None, None, None]


def test_보완요청_재제출_완료_재열기까지_빠짐없이_시간순으로_남는다(repo, case):
    go(
        repo,
        case.case_id,
        ASSIGN_STEP,
        START_STEP,
        (RV1, REQUEST_REVISION, {"reason": "  영상이 흐립니다  "}),
        (UP, RESUBMIT, {"note": "다시 찍은 영상으로 교체"}),
        START_STEP,
        (RV1, COMPLETE, {"verdict": VERDICT_SUSPECT}),
        (ADMIN, REOPEN, {"reason": "판정 재검토"}),
        (RV1, COMPLETE, {"verdict": VERDICT_NORMAL}),
    )
    history = repo.list_history(case.case_id)
    assert [h.event for h in history] == [
        "register", "assign", "start_review", "request_revision", "resubmit",
        "start_review", "complete", "reopen", "complete",
    ]
    assert [h.created_at for h in history] == sorted(h.created_at for h in history)
    # 이전 상태 → 이후 상태가 끊김 없이 이어진다
    for before, after in zip(history, history[1:]):
        assert after.from_status == before.to_status
    reasons = {h.event: h.reason for h in history if h.reason}
    assert reasons == {"request_revision": "영상이 흐립니다", "resubmit": "다시 찍은 영상으로 교체", "reopen": "판정 재검토"}
    assert [h.verdict for h in history if h.verdict] == [VERDICT_SUSPECT, VERDICT_NORMAL]
    assert repo.get_case(case.case_id).verdict == VERDICT_NORMAL


def test_재제출하면_보완_메모가_저장된다(repo, case):
    at_status(repo, case, STATUS_NEEDS_REVISION)
    out = change_case_status(repo, UP, case.case_id, RESUBMIT, note="  영상을 교체했습니다 ")
    assert out.status == STATUS_ASSIGNED and out.assignee_uid == "rv1"  # 담당자는 그대로
    (note,) = resubmit_notes(repo, case.case_id)
    assert (note.body, note.author_uid, note.kind) == ("영상을 교체했습니다", "up1", NOTE_KIND_RESUBMIT)


def test_재열기해도_판정은_남고_다음_완료가_덮어쓴다(repo, case):
    at_status(repo, case, STATUS_COMPLETED)
    out = change_case_status(repo, ADMIN, case.case_id, REOPEN, reason="재검토")
    assert out.status == STATUS_IN_REVIEW and out.verdict == VERDICT_NORMAL
    out = complete(repo, RV1, case.case_id, verdict=VERDICT_SUSPECT)
    assert out.verdict == VERDICT_SUSPECT


def test_검토_시작과_보완요청에는_판정과_담당자를_바꾸지_않는다(repo, case):
    at_status(repo, case, STATUS_ASSIGNED)
    # 쓰지 않는 입력은 무시한다(화면이 잘못 넘겨도 다른 값이 바뀌지 않게)
    out = change_case_status(repo, RV1, case.case_id, START_REVIEW, assignee_uid="rv2")
    assert out.assignee_uid == "rv1" and out.verdict is None
    assert repo.list_history(case.case_id)[-1].reason is None


# ---------------------------------------------------------------- 권한 (서비스를 직접 불러도 막힌다)

CASES_BY_STATUS = [
    (STATUS_RECEIVED, ASSIGN, {"assignee_uid": "rv1"}),
    (STATUS_ASSIGNED, START_REVIEW, {}),
    (STATUS_IN_REVIEW, COMPLETE, {}),  # 판정은 케이스에 미리 저장된 리포트(정상 소견)에서
    (STATUS_IN_REVIEW, REQUEST_REVISION, {"reason": "r"}),
    (STATUS_NEEDS_REVISION, RESUBMIT, {"note": "n"}),
    (STATUS_COMPLETED, REOPEN, {"reason": "r"}),
]

# 동작별로 할 수 있는 사람(design.md 6절)
ALLOWED = {
    ASSIGN: {"adm"},
    START_REVIEW: {"adm", "rv1"},
    COMPLETE: {"adm", "rv1"},
    REQUEST_REVISION: {"adm", "rv1"},
    RESUBMIT: {"adm", "up1"},
    REOPEN: {"adm"},
}
EVERYONE = [ADMIN, RV1, RV2, UP, UP2, NO_ROLE]


@pytest.mark.parametrize("status, action, kwargs", CASES_BY_STATUS, ids=[a for _, a, _ in CASES_BY_STATUS])
@pytest.mark.parametrize("actor", EVERYONE, ids=lambda a: a["uid"])
def test_역할별로_허용과_거부(repo, case, status, action, kwargs, actor):
    current = at_status(repo, case, status)
    before = len(repo.list_history(case.case_id))
    if actor["uid"] in ALLOWED[action]:
        out = change_case_status(repo, actor, case.case_id, action, **kwargs)
        assert out.status != status
        assert len(repo.list_history(case.case_id)) == before + 1
        assert repo.list_history(case.case_id)[-1].actor_uid == actor["uid"]
    else:
        with pytest.raises(PermissionDenied):
            change_case_status(repo, actor, case.case_id, action, **kwargs)
        assert repo.get_case(case.case_id) == current
        assert len(repo.list_history(case.case_id)) == before
        assert resubmit_notes(repo, case.case_id) == []


def test_로그인_정보가_없으면_거부(repo, case):
    with pytest.raises(PermissionDenied):
        change_case_status(repo, None, case.case_id, ASSIGN, assignee_uid="rv1")


def test_권한검사가_전이검사보다_먼저다(repo, case):
    # 등록자가 접수 상태 케이스를 완료하려 하면 "권한 없음"이 먼저 나온다(상태 규칙 오류가 아니라).
    with pytest.raises(PermissionDenied):
        change_case_status(repo, UP, case.case_id, COMPLETE)


@pytest.mark.parametrize("status, action, kwargs", CASES_BY_STATUS, ids=[a for _, a, _ in CASES_BY_STATUS])
def test_allowed_actions는_상태와_권한을_모두_본다(repo, case, status, action, kwargs):
    current = at_status(repo, case, status)
    for actor in EVERYONE:
        expected = [action] if actor["uid"] in ALLOWED[action] else []
        if status == STATUS_IN_REVIEW and expected:
            expected = [COMPLETE, REQUEST_REVISION]
        assert allowed_actions(actor, current) == expected, actor["uid"]


# ---------------------------------------------------------------- 전이·조건


@pytest.mark.parametrize(
    "status, action, kwargs",
    [
        (STATUS_RECEIVED, COMPLETE, {}),  # 접수 → 완료
        (STATUS_COMPLETED, ASSIGN, {"assignee_uid": "rv1"}),  # 완료 → 배정
        (STATUS_ASSIGNED, REOPEN, {"reason": "r"}),
        (STATUS_RECEIVED, START_REVIEW, {}),
    ],
)
def test_표에_없는_전이는_관리자도_거부되고_아무것도_바뀌지_않는다(repo, case, status, action, kwargs):
    current = at_status(repo, case, status)
    before = repo.list_history(case.case_id)
    with pytest.raises(TransitionError):
        change_case_status(repo, ADMIN, case.case_id, action, **kwargs)
    assert repo.get_case(case.case_id) == current
    assert repo.list_history(case.case_id) == before


def test_영상이_없으면_배정을_거부한다(repo):
    empty = repo.create_case(exam_type="chest_xray_pa", registrant_uid="up1")
    with pytest.raises(TransitionError, match="영상이 1장 이상"):
        change_case_status(repo, ADMIN, empty.case_id, ASSIGN, assignee_uid="rv1")
    assert repo.get_case(empty.case_id).status == STATUS_RECEIVED


@pytest.mark.parametrize("assignee", [None, "", "  "])
def test_담당자를_고르지_않으면_배정을_거부한다(repo, case, assignee):
    with pytest.raises(TransitionError, match="담당자"):
        change_case_status(repo, ADMIN, case.case_id, ASSIGN, assignee_uid=assignee)


@pytest.mark.parametrize("assignee", ["up1", "adm", "ghost"])
def test_검토자가_아닌_사람은_담당자가_될_수_없다(repo, case, assignee):
    with pytest.raises(ReviewError, match="검토자 역할"):
        change_case_status(repo, ADMIN, case.case_id, ASSIGN, assignee_uid=assignee)
    assert repo.get_case(case.case_id).assignee_uid is None
    assert len(repo.list_history(case.case_id)) == 1


@pytest.mark.parametrize("report_verdict, name", [("hold", "판단 보류"), ("", "미정")])
def test_리포트_판정이_보류나_미정이면_완료를_거부하고_아무것도_바꾸지_않는다(repo, case, report_verdict, name):
    at_status(repo, case, STATUS_IN_REVIEW)
    write_report(repo, case.case_id, report_verdict)  # 최신 판이 보류·미정
    before = len(repo.list_history(case.case_id))
    with pytest.raises(TransitionError, match=f"'{name}'이면 완료할 수 없습니다"):
        change_case_status(repo, RV1, case.case_id, COMPLETE)
    after = repo.get_case(case.case_id)
    assert after.status == STATUS_IN_REVIEW and after.verdict is None
    assert len(repo.list_history(case.case_id)) == before


def test_완료하면_최신_리포트의_최신_판_판정이_케이스와_history에_저장된다(repo, case):
    at_status(repo, case, STATUS_IN_REVIEW)
    write_report(repo, case.case_id, "hold")  # 보류였다가
    write_report(repo, case.case_id, VERDICT_SUSPECT)  # 새 판에서 이상 소견 의심으로 고침
    out = change_case_status(repo, RV1, case.case_id, COMPLETE)
    assert out.status == STATUS_COMPLETED and out.verdict == VERDICT_SUSPECT
    assert repo.list_history(case.case_id)[-1].verdict == VERDICT_SUSPECT


def test_재열기_뒤_리포트_판정을_바꾸고_다시_완료하면_새_판정으로_덮어쓴다(repo, case):
    at_status(repo, case, STATUS_COMPLETED)  # 정상 소견으로 완료
    change_case_status(repo, ADMIN, case.case_id, REOPEN, reason="재검토")
    write_report(repo, case.case_id, VERDICT_SUSPECT)
    assert change_case_status(repo, RV1, case.case_id, COMPLETE).verdict == VERDICT_SUSPECT
    assert [h.verdict for h in repo.list_history(case.case_id) if h.verdict] == [VERDICT_NORMAL, VERDICT_SUSPECT]


def test_완료에_판정을_직접_넘길_수_없다(repo, case):
    """판정은 리포트에서만 정한다. 서비스 함수는 verdict 입력을 받지 않는다."""
    at_status(repo, case, STATUS_IN_REVIEW)
    with pytest.raises(TypeError):
        change_case_status(repo, RV1, case.case_id, COMPLETE, verdict=VERDICT_SUSPECT)
    assert repo.get_case(case.case_id).status == STATUS_IN_REVIEW


@pytest.mark.parametrize("status, action", [(STATUS_IN_REVIEW, REQUEST_REVISION), (STATUS_COMPLETED, REOPEN)])
def test_사유가_없으면_보완요청과_재열기를_거부한다(repo, case, status, action):
    at_status(repo, case, status)
    with pytest.raises(TransitionError, match="사유"):
        change_case_status(repo, ADMIN, case.case_id, action, reason="   ")
    assert repo.get_case(case.case_id).status == status


def test_메모가_없으면_재제출을_거부하고_메모도_남기지_않는다(repo, case):
    at_status(repo, case, STATUS_NEEDS_REVISION)
    with pytest.raises(TransitionError, match="보완 내용 메모"):
        change_case_status(repo, UP, case.case_id, RESUBMIT, note="")
    assert resubmit_notes(repo, case.case_id) == []
    assert repo.get_case(case.case_id).status == STATUS_NEEDS_REVISION


def test_리포트가_없으면_완료를_거부하고_리포트를_쓰면_완료된다(repo):
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid="up1")
    add_image(repo, c.case_id)
    go(repo, c.case_id, ASSIGN_STEP, START_STEP)
    repo.add_note(case_id=c.case_id, body="메모만 있음", author_uid="rv1")  # 메모는 리포트가 아니다
    with pytest.raises(TransitionError, match="리포트"):
        change_case_status(repo, RV1, c.case_id, COMPLETE)
    assert repo.get_case(c.case_id).status == STATUS_IN_REVIEW

    write_report(repo, c.case_id)
    assert change_case_status(repo, RV1, c.case_id, COMPLETE).status == STATUS_COMPLETED


def test_너무_긴_재제출_메모는_거부하고_상태를_바꾸지_않는다(repo, case):
    at_status(repo, case, STATUS_NEEDS_REVISION)
    with pytest.raises(ReviewError, match="이하로"):
        change_case_status(repo, UP, case.case_id, RESUBMIT, note="가" * 2001)
    assert resubmit_notes(repo, case.case_id) == []
    assert repo.get_case(case.case_id).status == STATUS_NEEDS_REVISION


@pytest.mark.parametrize("case_id", ["nope", "", "  ", None, "a/b"])
def test_없는_케이스는_ReviewError(repo, case_id):
    with pytest.raises(ReviewError, match="찾을 수 없습니다"):
        change_case_status(repo, ADMIN, case_id, ASSIGN, assignee_uid="rv1")


def test_알_수_없는_동작은_ReviewError(repo, case):
    with pytest.raises(ReviewError, match="알 수 없는 동작"):
        change_case_status(repo, ADMIN, case.case_id, "delete")


# ---------------------------------------------------------------- 충돌 (expected_status)


class StaleRepo(InMemoryRepo):
    """서비스가 케이스를 읽은 직후 다른 사람이 상태를 바꾼 상황을 만든다."""

    def __init__(self, base: InMemoryRepo, *, then):
        self.__dict__.update(base.__dict__)
        self._then = then

    def get_case(self, case_id):
        record = super().get_case(case_id)
        if self._then:
            then, self._then = self._then, None
            then(self)
        return record


def test_다른_사람이_먼저_바꾸면_충돌_안내를_하고_상태가_꼬이지_않는다(repo, case):
    at_status(repo, case, STATUS_IN_REVIEW)

    def other_reviewer_completes(r):
        InMemoryRepo.change_status(
            r, case.case_id, to_status=STATUS_COMPLETED, actor_uid="adm", event="complete",
            expected_status=STATUS_IN_REVIEW, verdict=VERDICT_NORMAL,
        )

    stale = StaleRepo(repo, then=other_reviewer_completes)
    with pytest.raises(ReviewConflictError) as err:
        change_case_status(stale, RV1, case.case_id, REQUEST_REVISION, reason="r")
    assert err.value.message == CONFLICT_MESSAGE
    assert isinstance(err.value, ReviewError)
    assert stale.get_case(case.case_id).status == STATUS_COMPLETED
    assert [h.event for h in stale.list_history(case.case_id)][-1] == "complete"


def test_두_사람이_같은_케이스를_동시에_배정하면_한쪽만_된다(repo, case):
    def other_admin_assigns(r):
        InMemoryRepo.change_status(
            r, case.case_id, to_status=STATUS_ASSIGNED, actor_uid="adm", event="assign",
            assignee_uid="rv2", expected_status=STATUS_RECEIVED,
        )

    stale = StaleRepo(repo, then=other_admin_assigns)
    with pytest.raises(ReviewConflictError):
        change_case_status(stale, ADMIN, case.case_id, ASSIGN, assignee_uid="rv1")
    assert stale.get_case(case.case_id).assignee_uid == "rv2"
    assert [h.event for h in stale.list_history(case.case_id)] == ["register", "assign"]


# ---------------------------------------------------------------- 이력 조회


def test_이력은_시간순이고_실행자_이메일을_함께_준다(repo, case):
    go(repo, case.case_id, ASSIGN_STEP, START_STEP)
    page = case_history(repo, ADMIN, case.case_id)
    assert [h.event for h in page.entries] == ["register", "assign", "start_review"]
    assert page.total == 3 and not page.has_more
    assert page.emails == {"adm": "adm@example.com", "rv1": "rv1@example.com", "up1": "up1@example.com"}


def test_이력은_최근_limit건만_주고_더_있는지_알려준다(repo, case):
    at_status(repo, case, STATUS_COMPLETED)  # 기록 4건
    page = case_history(repo, ADMIN, case.case_id, limit=2)
    assert [h.event for h in page.entries] == ["start_review", "complete"]
    assert page.total == 4 and page.has_more
    assert case_history(repo, ADMIN, case.case_id, limit=4).has_more is False


@pytest.mark.parametrize("limit", [0, -1, True, "20"])
def test_이력_limit은_1_이상의_정수(repo, case, limit):
    with pytest.raises(ReviewError):
        case_history(repo, ADMIN, case.case_id, limit=limit)


@pytest.mark.parametrize("actor, ok", [(ADMIN, True), (RV1, True), (RV2, False), (UP, True), (UP2, False), (NO_ROLE, False)])
def test_케이스를_볼_수_없는_역할에는_이력을_주지_않는다(repo, case, actor, ok):
    at_status(repo, case, STATUS_ASSIGNED)
    if ok:
        assert case_history(repo, actor, case.case_id).total == 2
    else:
        with pytest.raises(PermissionDenied):
            case_history(repo, actor, case.case_id)


def test_없는_케이스의_이력은_ReviewError(repo):
    with pytest.raises(ReviewError, match="찾을 수 없습니다"):
        case_history(repo, ADMIN, "nope")
    with pytest.raises(ReviewError):
        case_history(repo, ADMIN, "  ")


def test_사용자_문서가_없는_실행자는_이메일에서_빠진다(repo):
    c = repo.create_case(exam_type="t", registrant_uid="ghost-uploader")
    page = case_history(repo, ADMIN, c.case_id)
    assert page.emails == {}
    assert dataclasses.replace(page, entries=[]).has_more is True  # total은 그대로
