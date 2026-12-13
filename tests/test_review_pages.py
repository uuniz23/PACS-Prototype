"""검토·이력 화면 테스트 (Streamlit AppTest).

로그인(requests.post)과 저장소(get_repo)를 가짜로 바꾼다. 케이스 목록에서 행을 고르는 것은 AppTest가
흉내 내지 못하므로, 고른 결과인 `selected_case_id`를 세션에 직접 넣거나 케이스 ID 칸에 입력한다.
"""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from app.core.state_machine import EVENT_LABELS
from app.pages import history as history_page
from app.pages import review as review_page
from app.services import auth, firebase_client, review
from app.services.repo import (
    NOTE_KIND_REPORT,
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_RECEIVED,
    VERDICT_NORMAL,
)
from tests.fakes.memory_repo import InMemoryRepo

UID = "uid-1"
EMAIL = "me@example.com"
SHA = "d" * 64
REVIEW = "✅ 검토"
HISTORY = "🕘 이력"


class FakeResponse:
    status_code = 200

    def json(self):
        return {"localId": UID, "email": EMAIL, "idToken": "t", "refreshToken": "r", "expiresIn": "3600"}


@pytest.fixture(autouse=True)
def fake_login(monkeypatch):
    monkeypatch.setattr(auth.requests, "post", lambda *a, **kw: FakeResponse())


@pytest.fixture
def repo(monkeypatch):
    r = InMemoryRepo()
    monkeypatch.setattr(firebase_client, "get_repo", lambda secrets=None: r)
    r.put_user("rv-a", "rva@example.com", "reviewer")
    r.put_user("rv-b", "rvb@example.com", "reviewer")
    r.put_user("up-x", "upx@example.com", "uploader")
    return r


def new_case(repo, *, registrant=UID, images=1):
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid=registrant)
    for i in range(images):
        repo.add_image(
            case_id=c.case_id, rel_path=f"{c.case_id}/i{i}/original.dcm", fmt="dicom", size_bytes=1, sha256=SHA,
            uploader_uid=registrant,
        )
    return c


def move(repo, case_id, *steps):
    """(동작, 다음 상태, 입력)을 Repo로 바로 적용한다(화면 테스트의 준비 단계)."""
    for event, to_status, extra in steps:
        repo.change_status(case_id, to_status=to_status, actor_uid="adm-x", event=event, **extra)


def login_as(repo, tmp_path, role, *, selected=None):
    if role is not None:
        repo.put_user(UID, EMAIL, role)
    at = AppTest.from_file("../streamlit_app.py", default_timeout=30)
    at.secrets["firebase"] = {"api_key": "test-api-key"}
    at.secrets["storage"] = {"root_dir": str(tmp_path / "uploads")}
    at.run()
    at.text_input[0].input(EMAIL)
    at.text_input[1].input("pw")
    at.button[0].click().run()
    assert not at.exception
    if selected is not None:
        at.session_state["selected_case_id"] = selected
    return at


def open_menu(at, name):
    at.sidebar.radio[0].set_value(name).run()
    assert not at.exception, at.exception
    return at


def submit(at, label):
    """본문에서 label인 버튼(폼 제출 버튼 포함)을 누른다."""
    buttons = [b for b in at.main.button if b.label == label]
    assert buttons, f"{label!r} 버튼이 없음: {[b.label for b in at.main.button]}"
    buttons[0].click().run()
    assert not at.exception, at.exception
    return at


STATUS_BUTTONS = set(EVENT_LABELS.values()) | {"🕘 이 케이스의 이력 보기"}


def labels(at):
    """본문 버튼 중 상태 변경 영역의 것만(메모·리포트 탭 버튼은 Task 12 테스트가 본다)."""
    return [b.label for b in at.main.button if b.label in STATUS_BUTTONS]


def texts(elements):
    return " ".join(e.value for e in elements)


def metric(at, label):
    return next(m.value for m in at.metric if m.label == label)


def test_메뉴_이름이_라우트와_같다():
    import streamlit_app

    assert review_page.HISTORY_PAGE in streamlit_app.ROUTES
    assert REVIEW in streamlit_app.ROUTES and HISTORY in streamlit_app.ROUTES


# ---------------------------------------------------------------- 검토 화면


def test_케이스를_고르지_않으면_안내만_보여준다(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, "admin"), REVIEW)
    assert "케이스를 먼저 골라" in texts(at.info)
    assert labels(at) == []


def test_역할이_없으면_화면을_쓸_수_없다(repo, tmp_path):
    c = new_case(repo)
    at = open_menu(login_as(repo, tmp_path, None, selected=c.case_id), REVIEW)
    assert "역할이 지정되지 않아" in texts(at.warning)
    assert labels(at) == []


def test_관리자는_검토자를_골라_배정한다(repo, tmp_path):
    c = new_case(repo, registrant="up-x")
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), REVIEW)
    assert metric(at, "상태") == "접수" and metric(at, "담당자") == "미배정"
    assert "담당자 배정" in labels(at)
    box = at.main.selectbox[0]
    assert box.options == ["rva@example.com", "rvb@example.com"]  # 검토자만, 이메일로

    box.set_value("rv-b")
    submit(at, "담당자 배정")
    assert "'담당자 배정' 완료" in texts(at.success)
    assert metric(at, "상태") == "배정" and metric(at, "담당자") == "rvb@example.com"
    out = repo.get_case(c.case_id)
    assert (out.status, out.assignee_uid) == (STATUS_ASSIGNED, "rv-b")


def test_검토자를_고르지_않고_배정하면_이유를_보여준다(repo, tmp_path):
    c = new_case(repo)
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), REVIEW)
    submit(at, "담당자 배정")
    assert "담당자를 골라 주세요" in texts(at.error)
    assert repo.get_case(c.case_id).status == STATUS_RECEIVED


def test_영상이_없으면_배정을_거부한다(repo, tmp_path):
    c = new_case(repo, images=0)
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), REVIEW)
    at.main.selectbox[0].set_value("rv-a")
    submit(at, "담당자 배정")
    assert "영상이 1장 이상" in texts(at.error)
    assert repo.get_case(c.case_id).status == STATUS_RECEIVED


def test_담당_검토자는_검토를_시작하고_리포트_판정으로_완료한다(repo, tmp_path):
    c = new_case(repo, registrant="up-x")
    move(repo, c.case_id, ("assign", STATUS_ASSIGNED, {"assignee_uid": UID}))
    at = open_menu(login_as(repo, tmp_path, "reviewer", selected=c.case_id), REVIEW)
    assert labels(at) == ["🕘 이 케이스의 이력 보기", "검토 시작"]
    submit(at, "검토 시작")
    assert metric(at, "상태") == "검토 중"
    assert labels(at) == ["🕘 이 케이스의 이력 보기", "완료 처리", "보완 요청"]

    assert not at.main.radio  # 완료할 때 판정을 고르는 칸은 없다(리포트 판정을 쓴다)
    assert "리포트가 아직 없습니다" in texts(at.warning)
    submit(at, "완료 처리")  # 리포트가 아직 없음
    assert "리포트를 먼저 작성" in texts(at.error)
    assert repo.get_case(c.case_id).status == STATUS_IN_REVIEW

    hold = repo.add_note(
        case_id=c.case_id, body="# 리포트", author_uid=UID, kind=NOTE_KIND_REPORT, meta={"verdict": "hold"}
    )
    at.run()
    assert "'판단 보류'이라 완료할 수 없습니다" in texts(at.warning)
    submit(at, "완료 처리")
    assert "'판단 보류'이면 완료할 수 없습니다" in texts(at.error)
    assert repo.get_case(c.case_id).status == STATUS_IN_REVIEW

    repo.add_note(  # 리포트를 새 판으로 고쳐 정상 소견으로
        case_id=c.case_id, body="# 리포트", author_uid=UID, kind=NOTE_KIND_REPORT,
        replaces_note_id=hold.note_id, meta={"verdict": VERDICT_NORMAL},
    )
    at.run()
    assert "최신 리포트 판정: **정상 소견**" in "\n".join(e.value for e in at.info)
    submit(at, "완료 처리")
    assert metric(at, "상태") == "완료" and metric(at, "판정") == "정상 소견"
    assert repo.get_case(c.case_id).verdict == VERDICT_NORMAL
    assert labels(at) == ["🕘 이 케이스의 이력 보기"]  # 재열기는 관리자만
    assert "할 수 있는 상태 변경이 없습니다" in texts(at.caption)


def test_보완_요청은_사유가_필요하다(repo, tmp_path):
    c = new_case(repo)
    move(repo, c.case_id, ("assign", STATUS_ASSIGNED, {"assignee_uid": UID}), ("start_review", STATUS_IN_REVIEW, {}))
    at = open_menu(login_as(repo, tmp_path, "reviewer", selected=c.case_id), REVIEW)
    submit(at, "보완 요청")
    assert "사유" in texts(at.error)
    at.main.text_area[0].input("영상이 흐립니다")
    submit(at, "보완 요청")
    assert metric(at, "상태") == "보완 필요"
    assert repo.list_history(c.case_id)[-1].reason == "영상이 흐립니다"


def test_담당이_아닌_검토자는_케이스를_볼_수_없다(repo, tmp_path):
    c = new_case(repo)
    move(repo, c.case_id, ("assign", STATUS_ASSIGNED, {"assignee_uid": "rv-a"}))
    at = open_menu(login_as(repo, tmp_path, "reviewer", selected=c.case_id), REVIEW)
    assert "권한이 없습니다" in texts(at.error)
    assert labels(at) == []


def test_등록자는_보완_필요인_자기_케이스만_재제출한다(repo, tmp_path):
    c = new_case(repo)
    move(
        repo, c.case_id,
        ("assign", STATUS_ASSIGNED, {"assignee_uid": "rv-a"}),
        ("start_review", STATUS_IN_REVIEW, {}),
    )
    at = open_menu(login_as(repo, tmp_path, "uploader", selected=c.case_id), REVIEW)
    assert labels(at) == ["🕘 이 케이스의 이력 보기"]  # 검토 중에는 할 수 있는 것이 없다

    move(repo, c.case_id, ("request_revision", STATUS_NEEDS_REVISION, {"reason": "r"}))
    at.run()
    assert "재제출" in labels(at)
    submit(at, "재제출")
    assert "보완 내용 메모" in texts(at.error)
    at.main.text_area[0].input("영상을 교체했습니다")
    submit(at, "재제출")
    assert metric(at, "상태") == "배정" and metric(at, "담당자") == "rva@example.com"
    assert [n.body for n in repo.list_notes(c.case_id)] == ["영상을 교체했습니다"]


def test_관리자는_재열기할_수_있고_이전_판정을_안내한다(repo, tmp_path):
    c = new_case(repo)
    move(
        repo, c.case_id,
        ("assign", STATUS_ASSIGNED, {"assignee_uid": "rv-a"}),
        ("start_review", STATUS_IN_REVIEW, {}),
        ("complete", STATUS_COMPLETED, {"verdict": VERDICT_NORMAL}),
    )
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), REVIEW)
    assert labels(at) == ["🕘 이 케이스의 이력 보기", "재열기"]
    at.main.text_area[0].input("판정 재검토")
    submit(at, "재열기")
    assert metric(at, "상태") == "검토 중" and metric(at, "판정") == "정상 소견"
    assert "이전 완료 때 저장된 판정" in texts(at.caption)


def test_다른_사람이_먼저_바꾸면_새로고침_안내를_보여준다(repo, tmp_path, monkeypatch):
    # 버튼을 누른 뒤 서비스가 케이스를 읽고 저장하기 전에, 다른 관리자가 먼저 배정한 상황
    c = new_case(repo)
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), REVIEW)

    original = InMemoryRepo.change_status

    def someone_else_first(self, case_id, **kwargs):
        original(self, case_id, to_status=STATUS_ASSIGNED, actor_uid="other", event="assign",
                 assignee_uid="rv-a", expected_status=STATUS_RECEIVED)
        return original(self, case_id, **kwargs)

    monkeypatch.setattr(InMemoryRepo, "change_status", someone_else_first)
    at.main.selectbox[0].set_value("rv-b")
    submit(at, "담당자 배정")
    assert review.CONFLICT_MESSAGE in texts(at.error)
    assert repo.get_case(c.case_id).assignee_uid == "rv-a"


def test_케이스_ID를_직접_입력해도_된다(repo, tmp_path):
    c = new_case(repo)
    at = open_menu(login_as(repo, tmp_path, "admin"), REVIEW)
    at.main.text_input[0].input(c.case_id).run()
    assert not at.exception
    assert metric(at, "상태") == "접수"
    assert at.session_state["selected_case_id"] == c.case_id


def test_없는_케이스_ID는_오류를_보여준다(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, "admin", selected="nope"), REVIEW)
    assert "찾을 수 없습니다" in texts(at.error)


def test_이력_보기_버튼은_이력_메뉴로_간다(repo, tmp_path):
    c = new_case(repo)
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), REVIEW)
    submit(at, "🕘 이 케이스의 이력 보기")
    assert at.title[0].value == "🕘 이력"


# ---------------------------------------------------------------- 이력 화면


def table_rows(at):
    return at.dataframe[0].value.to_dict("records")


def test_이력은_시간순_표로_한국어와_이메일을_보여준다(repo, tmp_path):
    c = new_case(repo, registrant="up-x")
    repo.put_user("adm-x", "admx@example.com", "admin")
    move(
        repo, c.case_id,
        ("assign", STATUS_ASSIGNED, {"assignee_uid": "rv-a"}),
        ("start_review", STATUS_IN_REVIEW, {}),
        ("request_revision", STATUS_NEEDS_REVISION, {"reason": "영상 흐림"}),
        ("resubmit", STATUS_ASSIGNED, {"reason": "교체함"}),
        ("start_review", STATUS_IN_REVIEW, {}),
        ("complete", STATUS_COMPLETED, {"verdict": "suspect"}),
    )
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), HISTORY)
    rows = table_rows(at)
    assert [r["동작"] for r in rows] == ["케이스 등록", "담당자 배정", "검토 시작", "보완 요청", "재제출", "검토 시작", "완료 처리"]
    assert rows[0]["상태 변화"] == "— → 접수"
    assert rows[3]["상태 변화"] == "검토 중 → 보완 필요" and rows[3]["사유·메모"] == "영상 흐림"
    assert rows[-1]["판정"] == "이상 소견 의심" and rows[0]["판정"] == ""
    assert rows[0]["실행자"] == "upx@example.com" and rows[1]["실행자"] == "admx@example.com"
    assert rows == sorted(rows, key=lambda r: r["시간"])
    assert "전체 7건 중 최근 7건" in texts(at.caption)
    assert "더 보기" not in labels(at)


def test_이력은_20건씩_보여주고_더_보기로_늘린다(repo, tmp_path):
    c = new_case(repo)
    for _ in range(12):  # 기록 1 + 24 = 25건
        move(repo, c.case_id, ("start_review", STATUS_IN_REVIEW, {}), ("complete", STATUS_COMPLETED, {"verdict": VERDICT_NORMAL}))
    at = open_menu(login_as(repo, tmp_path, "admin", selected=c.case_id), HISTORY)
    assert len(table_rows(at)) == 20
    assert table_rows(at)[-1]["동작"] == "완료 처리"  # 최근 기록이 보인다
    assert "전체 25건 중 최근 20건" in texts(at.caption)
    submit(at, "더 보기")
    assert len(table_rows(at)) == 25
    assert table_rows(at)[0]["동작"] == "케이스 등록"
    assert "더 보기" not in labels(at)


def test_다른_케이스를_고르면_더_보기가_처음부터다(repo, tmp_path):
    a, b = new_case(repo), new_case(repo)
    for case in (a, b):
        for _ in range(12):
            move(repo, case.case_id, ("start_review", STATUS_IN_REVIEW, {}), ("complete", STATUS_COMPLETED, {"verdict": VERDICT_NORMAL}))
    at = open_menu(login_as(repo, tmp_path, "admin", selected=a.case_id), HISTORY)
    submit(at, "더 보기")
    assert len(table_rows(at)) == 25
    at.main.text_input[0].input(b.case_id).run()
    assert len(table_rows(at)) == 20


@pytest.mark.parametrize("role, assignee, registrant, visible", [
    ("reviewer", UID, "up-x", True),
    ("reviewer", "rv-a", "up-x", False),
    ("uploader", None, UID, True),
    ("uploader", None, "up-x", False),
])
def test_케이스를_볼_수_없으면_이력을_보여주지_않는다(repo, tmp_path, role, assignee, registrant, visible):
    c = new_case(repo, registrant=registrant)
    if assignee:
        move(repo, c.case_id, ("assign", STATUS_ASSIGNED, {"assignee_uid": assignee}))
    at = open_menu(login_as(repo, tmp_path, role, selected=c.case_id), HISTORY)
    if visible:
        assert at.dataframe and not at.error
    else:
        assert not at.dataframe
        assert "권한이 없습니다" in texts(at.error)


def test_역할이_없으면_이력_화면을_쓸_수_없다(repo, tmp_path):
    c = new_case(repo)
    at = open_menu(login_as(repo, tmp_path, None, selected=c.case_id), HISTORY)
    assert "역할이 지정되지 않아" in texts(at.warning)
    assert not at.dataframe


def test_이력_화면도_케이스를_고르지_않으면_안내만(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, "admin"), HISTORY)
    assert "케이스 목록에서" in texts(at.info)
    assert history_page.HISTORY_PAGE_SIZE == 20
