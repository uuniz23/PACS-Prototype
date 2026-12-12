"""메모 서비스 테스트: 역할별 권한, 입력 검사, 새 판, 재제출 메모 종류."""

import pytest

from app.services.notes import MAX_NOTE_CHARS, NoteError, list_memo_threads, save_memo, save_resubmit_note
from app.services.permissions import PermissionDenied
from app.services.repo import STATUS_ASSIGNED, STATUS_NEEDS_REVISION
from tests.fakes.memory_repo import InMemoryRepo

ADMIN = {"uid": "a1", "role": "admin"}
REVIEWER = {"uid": "r1", "role": "reviewer"}
OTHER_REVIEWER = {"uid": "r2", "role": "reviewer"}
UPLOADER = {"uid": "u1", "role": "uploader"}
OTHER_UPLOADER = {"uid": "u2", "role": "uploader"}


@pytest.fixture
def repo():
    return InMemoryRepo()


@pytest.fixture
def case(repo):
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    return repo.change_status(c.case_id, to_status=STATUS_ASSIGNED, actor_uid="a1", event="assign", assignee_uid="r1")


@pytest.mark.parametrize("actor", [ADMIN, REVIEWER, UPLOADER])
def test_권한이_있는_역할은_메모를_쓸_수_있다(repo, case, actor):
    note = save_memo(repo, actor, case.case_id, "소견")
    assert note.kind == "memo" and note.author_uid == actor["uid"]


@pytest.mark.parametrize("actor", [OTHER_REVIEWER, OTHER_UPLOADER, {"uid": "x", "role": None}])
def test_권한이_없으면_거부하고_저장하지_않는다(repo, case, actor):
    with pytest.raises(PermissionDenied):
        save_memo(repo, actor, case.case_id, "소견")
    assert repo.list_notes(case.case_id) == []


@pytest.mark.parametrize("body", ["", "   ", None])
def test_빈_내용은_거부(repo, case, body):
    with pytest.raises(NoteError):
        save_memo(repo, ADMIN, case.case_id, body)
    assert repo.list_notes(case.case_id) == []


def test_너무_긴_내용은_거부하고_한계_길이는_허용(repo, case):
    with pytest.raises(NoteError):
        save_memo(repo, ADMIN, case.case_id, "가" * (MAX_NOTE_CHARS + 1))
    save_memo(repo, ADMIN, case.case_id, "가" * MAX_NOTE_CHARS)
    assert len(repo.list_notes(case.case_id)) == 1


def test_수정하면_새_판이_추가되고_이전_판도_조회된다(repo, case):
    first = save_memo(repo, REVIEWER, case.case_id, "처음")
    save_memo(repo, REVIEWER, case.case_id, "고침", replaces_note_id=first.note_id)
    (thread,) = list_memo_threads(repo, REVIEWER, case.case_id)
    assert thread.latest.body == "고침" and thread.edited
    assert [n.body for n in thread.previous] == ["처음"]
    assert len(repo.list_notes(case.case_id)) == 2


def test_다른_케이스의_메모를_이전_판으로_지정하면_거부(repo, case):
    other = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    foreign = save_memo(repo, ADMIN, other.case_id, "다른 케이스")
    with pytest.raises(NoteError):
        save_memo(repo, ADMIN, case.case_id, "x", replaces_note_id=foreign.note_id)
    assert repo.list_notes(case.case_id) == []


def test_메모_목록은_시간순이고_볼_권한이_없으면_거부(repo, case):
    save_memo(repo, ADMIN, case.case_id, "하나")
    save_memo(repo, ADMIN, case.case_id, "둘")
    assert [t.latest.body for t in list_memo_threads(repo, UPLOADER, case.case_id)] == ["하나", "둘"]
    with pytest.raises(PermissionDenied):
        list_memo_threads(repo, OTHER_UPLOADER, case.case_id)


def test_재제출_메모는_종류_resubmit으로_저장된다(repo, case):
    repo.change_status(case.case_id, to_status=STATUS_NEEDS_REVISION, actor_uid="r1", event="request_revision")
    note = save_resubmit_note(repo, UPLOADER, case.case_id, "영상을 다시 올렸습니다")
    assert note.kind == "resubmit"
    (thread,) = list_memo_threads(repo, UPLOADER, case.case_id)
    assert thread.latest.kind == "resubmit"


def test_재제출_메모는_보완_필요_상태의_등록자만(repo, case):
    with pytest.raises(PermissionDenied):
        save_resubmit_note(repo, UPLOADER, case.case_id, "x")  # 보완 필요가 아님
    repo.change_status(case.case_id, to_status=STATUS_NEEDS_REVISION, actor_uid="r1", event="request_revision")
    with pytest.raises(PermissionDenied):
        save_resubmit_note(repo, OTHER_UPLOADER, case.case_id, "x")
