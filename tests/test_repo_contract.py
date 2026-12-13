"""Repo 계약 테스트: 모든 Repo 구현이 같은 행동을 하는지 확인한다.

같은 테스트를 `repo` fixture가 주는 구현마다 한 번씩 돌린다.

    memory      InMemoryRepo (항상)
    fake        FirestoreRepo + 가짜 Firestore 클라이언트 (항상, 키 필요 없음)
    firestore   FirestoreRepo + 진짜 Firestore (RUN_FIRESTORE_TESTS=1 일 때만)

진짜 Firestore 테스트는 기본으로 건너뛴다. 돌리려면 `.streamlit/secrets.toml`에 키가 있는 PC에서

    RUN_FIRESTORE_TESTS=1 python -m pytest tests/test_repo_contract.py        (macOS/Linux/Git Bash)
    $env:RUN_FIRESTORE_TESTS=1; python -m pytest tests/test_repo_contract.py  (PowerShell)

테스트는 `test_<무작위>_` 접두어가 붙은 컬렉션에만 쓰고, 끝나면 그 문서를 지운다.
실제 컬렉션(`cases` 등)은 건드리지 않는다.

테스트를 추가할 때 지킬 것:
- 시각 순서를 보는 테스트는 `tick()`으로 만들기 사이에 잠깐 쉰다(진짜 DB는 시각이 같을 수 있다).
- 특정 구현의 내부(`_cases` 같은 속성)를 보지 않는다. Repo 메서드로만 확인한다.
"""

from __future__ import annotations

import os
import time
import tomllib
import uuid
from dataclasses import FrozenInstanceError
from datetime import timezone
from pathlib import Path

import pytest

from app.services.firebase_client import build_repo
from app.services.firestore_repo import FirestoreRepo
from app.services.repo import (
    ConflictError,
    InvalidValueError,
    NotFoundError,
    Repo,
    STATUS_ASSIGNED,
    STATUS_COMPLETED,
    STATUS_IN_REVIEW,
    STATUS_RECEIVED,
    VERDICT_NORMAL,
    VERDICT_SUSPECT,
)
from tests.fakes.fake_firestore import FAKE_SDK, FakeFirestore
from tests.fakes.memory_repo import InMemoryRepo

SHA = "a" * 64


def _memory():
    return InMemoryRepo(), lambda: None


def _fake_firestore():
    return FirestoreRepo(FakeFirestore(), sdk=FAKE_SDK), lambda: None


def _real_firestore():
    """진짜 Firestore. 켜 두지 않았거나 키가 없으면 건너뛴다."""
    if os.environ.get("RUN_FIRESTORE_TESTS") != "1":
        pytest.skip("진짜 Firestore 테스트는 RUN_FIRESTORE_TESTS=1 일 때만 돌린다.")
    secrets_path = Path(__file__).resolve().parents[1] / ".streamlit" / "secrets.toml"
    if not secrets_path.exists():
        pytest.skip(".streamlit/secrets.toml이 없다.")
    with secrets_path.open("rb") as f:
        service_account = tomllib.load(f).get("firebase_service_account")
    if not service_account:
        pytest.skip("secrets.toml에 [firebase_service_account]가 없다.")

    prefix = f"test_{uuid.uuid4().hex[:8]}_"
    repo = build_repo(service_account, prefix=prefix)

    def cleanup() -> None:
        # 이 테스트가 만든(접두어가 붙은) 컬렉션의 문서만 지운다.
        for name in repo.collection_names:
            for snap in repo._db.collection(name).stream():
                snap.reference.delete()

    return repo, cleanup


_IMPLEMENTATIONS = [("memory", _memory), ("fake", _fake_firestore), ("firestore", _real_firestore)]


@pytest.fixture(params=[name for name, _ in _IMPLEMENTATIONS])
def repo(request) -> Repo:
    made, cleanup = dict(_IMPLEMENTATIONS)[request.param]()
    try:
        yield made
    finally:
        cleanup()


def tick() -> None:
    """만든 시각이 서로 달라지도록 잠깐 쉰다."""
    time.sleep(0.003)


@pytest.fixture
def case(repo):
    return repo.create_case(exam_type="chest_xray", registrant_uid="u-reg")


@pytest.fixture
def image(repo, case):
    return repo.add_image(
        case_id=case.case_id,
        rel_path=f"{case.case_id}/img1/original.dcm",
        fmt="dicom",
        size_bytes=1234,
        sha256=SHA,
        uploader_uid="u-reg",
    )


# ---------------------------------------------------------------- 인터페이스


def test_구현이_Repo의_모든_메서드를_가진다(repo):
    assert isinstance(repo, Repo)


# ---------------------------------------------------------------- users


def test_put_user_새로_만들고_다시_읽는다(repo):
    saved = repo.put_user("u1", "a@x.com", "reviewer")
    assert saved.uid == "u1" and saved.email == "a@x.com" and saved.role == "reviewer"
    assert saved.created_at.tzinfo is not None  # UTC, 시간대 정보 있음
    assert saved.created_at.utcoffset() == timezone.utc.utcoffset(None)
    assert repo.get_user("u1") == saved


def test_put_user_두번째는_고치기이고_created_at은_유지된다(repo):
    first = repo.put_user("u1", "a@x.com", "uploader")
    tick()
    second = repo.put_user("u1", "b@x.com", "admin")
    assert second.email == "b@x.com" and second.role == "admin"
    assert second.created_at == first.created_at
    assert repo.get_user("u1").created_at == first.created_at  # 저장된 값도 그대로
    assert repo.get_user("u1").email == "b@x.com"
    assert len(repo.list_users()) == 1


def test_없는_사용자는_None(repo):
    assert repo.get_user("nobody") is None


def test_알_수_없는_역할은_거부(repo):
    with pytest.raises(InvalidValueError):
        repo.put_user("u1", "a@x.com", "superuser")
    assert repo.get_user("u1") is None  # 저장되지 않았다


@pytest.mark.parametrize("uid,email", [("", "a@x.com"), ("u1", ""), ("  ", "a@x.com")])
def test_빈_uid_email은_거부(repo, uid, email):
    with pytest.raises(InvalidValueError):
        repo.put_user(uid, email, "admin")


def test_list_users는_email_오름차순이고_limit을_지킨다(repo):
    repo.put_user("u1", "c@x.com", "admin")
    repo.put_user("u2", "a@x.com", "admin")
    repo.put_user("u3", "b@x.com", "admin")
    assert [u.email for u in repo.list_users()] == ["a@x.com", "b@x.com", "c@x.com"]
    assert [u.email for u in repo.list_users(limit=2)] == ["a@x.com", "b@x.com"]


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_limit이_잘못되면_거부(repo, limit):
    with pytest.raises(InvalidValueError):
        repo.list_users(limit=limit)


def test_set_user_role_처음_지정은_만들고_기록한다(repo):
    saved = repo.set_user_role("u1", email="a@x.com", role="reviewer", actor_uid="u-admin")
    assert (saved.uid, saved.email, saved.role) == ("u1", "a@x.com", "reviewer")
    assert repo.get_user("u1") == saved
    [log] = repo.list_role_history()
    assert (log.uid, log.email, log.from_role, log.to_role, log.actor_uid) == ("u1", "a@x.com", None, "reviewer", "u-admin")
    assert log.created_at.tzinfo is not None


def test_set_user_role_변경은_이전_역할을_기록하고_created_at은_유지된다(repo):
    first = repo.put_user("u1", "a@x.com", "uploader")
    tick()
    saved = repo.set_user_role("u1", email="a@x.com", role="admin", actor_uid="u-admin")
    assert saved.role == "admin" and saved.created_at == first.created_at
    [log] = repo.list_role_history()
    assert (log.from_role, log.to_role) == ("uploader", "admin")


def test_set_user_role_역할이_같으면_기록하지_않는다(repo):
    repo.set_user_role("u1", email="a@x.com", role="reviewer", actor_uid="u-admin")
    repo.set_user_role("u1", email="b@x.com", role="reviewer", actor_uid="u-admin")
    assert repo.get_user("u1").email == "b@x.com"
    assert len(repo.list_role_history()) == 1


@pytest.mark.parametrize(
    "kw",
    [
        {"role": "superuser"},
        {"email": ""},
        {"actor_uid": ""},
        {"actor_uid": "  "},
    ],
)
def test_set_user_role_잘못된_값은_거부하고_아무것도_바꾸지_않는다(repo, kw):
    args = {"email": "a@x.com", "role": "reviewer", "actor_uid": "u-admin", **kw}
    with pytest.raises(InvalidValueError):
        repo.set_user_role("u1", **args)
    assert repo.get_user("u1") is None
    assert repo.list_role_history() == []


@pytest.mark.parametrize("uid", ["a/b", "__x__", "x" * 1501])
def test_set_user_role_문서_ID로_쓸_수_없는_uid는_거부(repo, uid):
    with pytest.raises(InvalidValueError):
        repo.set_user_role(uid, email="a@x.com", role="reviewer", actor_uid="u-admin")
    assert repo.list_role_history() == []


def test_list_role_history는_최신이_먼저이고_limit을_지킨다(repo):
    repo.set_user_role("u1", email="a@x.com", role="uploader", actor_uid="u-admin")
    tick()
    repo.set_user_role("u1", email="a@x.com", role="reviewer", actor_uid="u-admin")
    tick()
    repo.set_user_role("u1", email="a@x.com", role="admin", actor_uid="u-admin")
    assert [c.to_role for c in repo.list_role_history()] == ["admin", "reviewer", "uploader"]
    assert [c.to_role for c in repo.list_role_history(limit=2)] == ["admin", "reviewer"]
    with pytest.raises(InvalidValueError):
        repo.list_role_history(limit=0)


# ---------------------------------------------------------------- cases


def test_create_case는_접수_상태이고_담당자는_없다(repo):
    c = repo.create_case(exam_type="chest_xray", registrant_uid="u-reg")
    assert c.case_id
    assert c.status == STATUS_RECEIVED
    assert c.assignee_uid is None
    assert c.registrant_uid == "u-reg"
    assert c.created_at == c.updated_at
    assert repo.get_case(c.case_id) == c


def test_case_id는_서로_다르다(repo):
    ids = {repo.create_case(exam_type="t", registrant_uid="u").case_id for _ in range(20)}
    assert len(ids) == 20


def test_create_case는_history에_등록_한줄을_남긴다(repo):
    c = repo.create_case(exam_type="t", registrant_uid="u-reg")
    (h,) = repo.list_history(c.case_id)
    assert (h.event, h.from_status, h.to_status, h.actor_uid) == ("register", None, STATUS_RECEIVED, "u-reg")


def test_create_case_actor를_따로_줄_수_있다(repo):
    # 관리자가 등록자 대신 등록하는 경우
    c = repo.create_case(exam_type="t", registrant_uid="u-reg", actor_uid="u-admin")
    assert repo.list_history(c.case_id)[0].actor_uid == "u-admin"
    assert c.registrant_uid == "u-reg"


@pytest.mark.parametrize("exam_type,reg", [("", "u"), ("t", ""), (" ", "u")])
def test_create_case_빈_값은_거부(repo, exam_type, reg):
    with pytest.raises(InvalidValueError):
        repo.create_case(exam_type=exam_type, registrant_uid=reg)
    assert repo.list_cases() == []


def test_없는_케이스는_None(repo):
    assert repo.get_case("nope") is None


def test_list_cases는_최신이_먼저(repo):
    a = repo.create_case(exam_type="t", registrant_uid="u")
    tick()
    b = repo.create_case(exam_type="t", registrant_uid="u")
    tick()
    c = repo.create_case(exam_type="t", registrant_uid="u")
    assert [x.case_id for x in repo.list_cases()] == [c.case_id, b.case_id, a.case_id]
    assert [x.case_id for x in repo.list_cases(limit=2)] == [c.case_id, b.case_id]


def test_list_cases_조건은_모두_만족해야_한다(repo):
    c1 = repo.create_case(exam_type="t", registrant_uid="r1")
    c2 = repo.create_case(exam_type="t", registrant_uid="r1")
    c3 = repo.create_case(exam_type="t", registrant_uid="r2")
    repo.change_status(c1.case_id, to_status=STATUS_ASSIGNED, actor_uid="adm", event="assign", assignee_uid="rv1")
    repo.change_status(c3.case_id, to_status=STATUS_ASSIGNED, actor_uid="adm", event="assign", assignee_uid="rv1")

    ids = lambda **kw: {c.case_id for c in repo.list_cases(**kw)}  # noqa: E731
    assert ids(registrant_uid="r1") == {c1.case_id, c2.case_id}
    assert ids(assignee_uid="rv1") == {c1.case_id, c3.case_id}
    assert ids(status=STATUS_RECEIVED) == {c2.case_id}
    assert ids(status=STATUS_ASSIGNED, registrant_uid="r1") == {c1.case_id}
    assert ids(status=STATUS_ASSIGNED, assignee_uid="rv1", registrant_uid="r2") == {c3.case_id}
    assert ids(assignee_uid="nobody") == set()


def test_조건이_있는_list_cases도_최신이_먼저이고_limit을_지킨다(repo):
    ids = []
    for _ in range(4):
        tick()
        ids.append(repo.create_case(exam_type="t", registrant_uid="r1").case_id)
    repo.create_case(exam_type="t", registrant_uid="other")
    got = [c.case_id for c in repo.list_cases(registrant_uid="r1")]
    assert got == ids[::-1]
    assert [c.case_id for c in repo.list_cases(registrant_uid="r1", limit=2)] == ids[::-1][:2]


def test_list_cases_알_수_없는_status는_거부(repo):
    with pytest.raises(InvalidValueError):
        repo.list_cases(status="접수")  # 저장 값은 영어다


# ---------------------------------------------------------------- change_status


def test_change_status는_상태와_담당자를_바꾸고_history를_남긴다(repo, case):
    tick()
    out = repo.change_status(
        case.case_id, to_status=STATUS_ASSIGNED, actor_uid="u-admin", event="assign", assignee_uid="u-rev"
    )
    assert out.status == STATUS_ASSIGNED and out.assignee_uid == "u-rev"
    assert out.updated_at > case.updated_at
    assert out.created_at == case.created_at
    assert repo.get_case(case.case_id) == out

    reg, chg = repo.list_history(case.case_id)
    assert (chg.event, chg.from_status, chg.to_status, chg.actor_uid) == (
        "assign",
        STATUS_RECEIVED,
        STATUS_ASSIGNED,
        "u-admin",
    )
    assert reg.event == "register"


def test_assignee를_안주면_담당자는_그대로(repo, case):
    repo.change_status(case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", assignee_uid="rv")
    out = repo.change_status(case.case_id, to_status=STATUS_IN_REVIEW, actor_uid="rv", event="start_review")
    assert out.assignee_uid == "rv"


def test_reason이_history에_남는다(repo, case):
    repo.change_status(case.case_id, to_status=STATUS_IN_REVIEW, actor_uid="rv", event="x", reason="사유 있음")
    assert repo.list_history(case.case_id)[-1].reason == "사유 있음"
    assert repo.list_history(case.case_id)[0].reason is None


def test_없는_케이스의_상태변경은_NotFound(repo):
    with pytest.raises(NotFoundError):
        repo.change_status("nope", to_status=STATUS_ASSIGNED, actor_uid="a", event="e")


def test_알_수_없는_상태는_거부하고_아무것도_바꾸지_않는다(repo, case):
    with pytest.raises(InvalidValueError):
        repo.change_status(case.case_id, to_status="보완 필요", actor_uid="a", event="e")
    assert repo.get_case(case.case_id) == case
    assert len(repo.list_history(case.case_id)) == 1


@pytest.mark.parametrize("field", ["actor_uid", "event"])
def test_빈_actor_event는_거부하고_아무것도_바꾸지_않는다(repo, case, field):
    kwargs = {"to_status": STATUS_ASSIGNED, "actor_uid": "a", "event": "e", field: ""}
    with pytest.raises(InvalidValueError):
        repo.change_status(case.case_id, **kwargs)
    assert repo.get_case(case.case_id) == case
    assert len(repo.list_history(case.case_id)) == 1


def test_빈_reason은_거부(repo, case):
    with pytest.raises(InvalidValueError):
        repo.change_status(case.case_id, to_status=STATUS_IN_REVIEW, actor_uid="a", event="e", reason="  ")


def test_expected_status가_맞으면_통과(repo, case):
    out = repo.change_status(
        case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="e", expected_status=STATUS_RECEIVED
    )
    assert out.status == STATUS_ASSIGNED


def test_expected_status가_다르면_Conflict이고_바뀌지_않는다(repo, case):
    with pytest.raises(ConflictError):
        repo.change_status(
            case.case_id, to_status=STATUS_IN_REVIEW, actor_uid="a", event="e", expected_status=STATUS_ASSIGNED
        )
    assert repo.get_case(case.case_id) == case
    assert len(repo.list_history(case.case_id)) == 1


def test_같은_기대_상태로_두_번_배정하면_두번째는_Conflict(repo, case):
    # 두 사람이 "접수 상태일 때만" 배정하려는 상황. (진짜 동시 실행 검사는 아니고, 순서대로 호출해 규칙만 확인한다.)
    repo.change_status(
        case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a1", event="assign", assignee_uid="rv1",
        expected_status=STATUS_RECEIVED,
    )
    with pytest.raises(ConflictError):
        repo.change_status(
            case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a2", event="assign", assignee_uid="rv2",
            expected_status=STATUS_RECEIVED,
        )
    assert repo.get_case(case.case_id).assignee_uid == "rv1"


def test_history는_케이스별로_따로_쌓인다(repo):
    a = repo.create_case(exam_type="t", registrant_uid="u")
    b = repo.create_case(exam_type="t", registrant_uid="u")
    repo.change_status(a.case_id, to_status=STATUS_ASSIGNED, actor_uid="x", event="assign")
    assert len(repo.list_history(a.case_id)) == 2
    assert len(repo.list_history(b.case_id)) == 1
    assert repo.list_history("nope") == []


def test_history는_시간_순서(repo, case):
    tick()
    repo.change_status(case.case_id, to_status=STATUS_ASSIGNED, actor_uid="x", event="assign")
    tick()
    repo.change_status(case.case_id, to_status=STATUS_IN_REVIEW, actor_uid="x", event="start_review")
    assert [h.event for h in repo.list_history(case.case_id)] == ["register", "assign", "start_review"]


# ---------------------------------------------------------------- 판정(verdict)


def test_새_케이스와_기록의_판정은_None(repo, case):
    assert case.verdict is None
    assert repo.get_case(case.case_id).verdict is None
    assert repo.list_history(case.case_id)[0].verdict is None


def test_판정을_주면_케이스와_history에_함께_남는다(repo, case):
    out = repo.change_status(
        case.case_id, to_status=STATUS_COMPLETED, actor_uid="rv", event="complete", verdict=VERDICT_SUSPECT,
    )
    assert out.verdict == VERDICT_SUSPECT
    assert repo.get_case(case.case_id).verdict == VERDICT_SUSPECT
    assert repo.list_history(case.case_id)[-1].verdict == VERDICT_SUSPECT


def test_판정을_안주면_케이스의_판정은_그대로이고_history는_None(repo, case):
    repo.change_status(case.case_id, to_status=STATUS_COMPLETED, actor_uid="rv", event="complete", verdict=VERDICT_NORMAL)
    tick()
    out = repo.change_status(case.case_id, to_status=STATUS_IN_REVIEW, actor_uid="adm", event="reopen", reason="r")
    assert out.verdict == VERDICT_NORMAL
    assert repo.get_case(case.case_id).verdict == VERDICT_NORMAL
    assert [h.verdict for h in repo.list_history(case.case_id)] == [None, VERDICT_NORMAL, None]


def test_다음_판정이_이전_판정을_덮어쓴다(repo, case):
    repo.change_status(case.case_id, to_status=STATUS_COMPLETED, actor_uid="rv", event="complete", verdict=VERDICT_NORMAL)
    tick()
    out = repo.change_status(
        case.case_id, to_status=STATUS_COMPLETED, actor_uid="rv", event="complete", verdict=VERDICT_SUSPECT,
    )
    assert out.verdict == VERDICT_SUSPECT


@pytest.mark.parametrize("bad", ["", "정상", "NORMAL", 1])
def test_알_수_없는_판정은_거부하고_아무것도_바꾸지_않는다(repo, case, bad):
    with pytest.raises(InvalidValueError):
        repo.change_status(case.case_id, to_status=STATUS_COMPLETED, actor_uid="rv", event="complete", verdict=bad)
    assert repo.get_case(case.case_id) == case
    assert len(repo.list_history(case.case_id)) == 1


def test_판정이_있어도_expected_status가_다르면_아무것도_바꾸지_않는다(repo, case):
    with pytest.raises(ConflictError):
        repo.change_status(
            case.case_id, to_status=STATUS_COMPLETED, actor_uid="rv", event="complete", verdict=VERDICT_NORMAL,
            expected_status=STATUS_IN_REVIEW,
        )
    assert repo.get_case(case.case_id).verdict is None
    assert len(repo.list_history(case.case_id)) == 1


# ---------------------------------------------------------------- images


def test_add_image(repo, case):
    img = repo.add_image(
        case_id=case.case_id,
        rel_path=f"{case.case_id}/i1/original.dcm",
        fmt="dicom",
        size_bytes=0,
        sha256=SHA,
        uploader_uid="u",
    )
    assert img.image_id and img.case_id == case.case_id
    assert img.size_bytes == 0
    assert repo.get_image(img.image_id) == img


def _img(repo, case, image_id, sha=SHA, **kw):
    return repo.add_image(
        case_id=case.case_id, rel_path=f"{case.case_id}/{image_id}/original.dcm", fmt="dicom", size_bytes=1,
        sha256=sha, uploader_uid="u", image_id=image_id, **kw,
    )


def test_점검_전에_올린_영상은_점검_결과가_None이다(repo, case):
    img = _img(repo, case, "old")
    assert img.check_codes is None and repo.get_image("old").check_codes is None
    assert repo.list_flagged_images() == []


def test_점검_결과를_함께_저장하고_문제가_있는_영상만_점검_필요로_찾는다(repo, case):
    ok = _img(repo, case, "ok", check_codes=[])
    bad = _img(repo, case, "bad", sha="b" * 64, check_codes=["view_mismatch", "no_spacing", "view_mismatch"])
    assert ok.check_codes == () and repo.get_image("ok").check_codes == ()
    assert bad.check_codes == ("view_mismatch", "no_spacing")  # 순서를 지키고 중복은 뺀다
    assert [i.image_id for i in repo.list_flagged_images()] == ["bad"]


def test_점검_결과를_다시_저장할_수_있다(repo, case):
    _img(repo, case, "old")
    got = repo.set_image_checks("old", ["duplicate"])
    assert got.check_codes == ("duplicate",) and repo.get_image("old").check_codes == ("duplicate",)
    assert [i.image_id for i in repo.list_flagged_images()] == ["old"]
    repo.set_image_checks("old", [])
    assert repo.get_image("old").check_codes == () and repo.list_flagged_images() == []
    with pytest.raises(NotFoundError):
        repo.set_image_checks("nope", [])


@pytest.mark.parametrize("bad", ["view_mismatch", [""], [3], None])
def test_잘못된_점검_코드는_거부한다(repo, case, bad):
    with pytest.raises(InvalidValueError):
        _img(repo, case, "x", check_codes=bad) if bad is not None else repo.set_image_checks("x", bad)
    assert repo.list_images(case.case_id) == []


def test_같은_파일로_등록된_영상을_찾는다(repo, case):
    _img(repo, case, "i1")
    _img(repo, case, "i2", sha="b" * 64)
    _img(repo, case, "i3")
    assert [i.image_id for i in repo.find_images_by_sha256(SHA)] == ["i1", "i3"]
    assert repo.find_images_by_sha256("c" * 64) == []
    assert repo.find_images_by_sha256("not-a-hash") == []


def test_없는_케이스에_영상을_못_붙인다(repo):
    with pytest.raises(NotFoundError):
        repo.add_image(case_id="nope", rel_path="a/b.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u")


def test_image_id를_주면_그_ID로_저장한다(repo, case):
    img = repo.add_image(
        case_id=case.case_id,
        rel_path=f"{case.case_id}/img-fixed/original.dcm",
        fmt="dicom",
        size_bytes=1,
        sha256=SHA,
        uploader_uid="u",
        image_id="img-fixed",
    )
    assert img.image_id == "img-fixed"
    assert repo.get_image("img-fixed") == img


def test_이미_있는_image_id는_거부하고_원래_문서를_그대로_둔다(repo, case):
    first = repo.add_image(
        case_id=case.case_id, rel_path="c/1.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u", image_id="dup"
    )
    with pytest.raises(ConflictError):
        repo.add_image(
            case_id=case.case_id, rel_path="c/2.dcm", fmt="dicom", size_bytes=2, sha256="b" * 64, uploader_uid="x",
            image_id="dup",
        )
    assert repo.get_image("dup") == first
    assert len(repo.list_images(case.case_id)) == 1


@pytest.mark.parametrize("bad", ["", "a/b", "..", "__x__", 5])
def test_문서_ID로_쓸_수_없는_image_id는_거부(repo, case, bad):
    with pytest.raises(InvalidValueError):
        repo.add_image(
            case_id=case.case_id, rel_path="c/1.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u", image_id=bad
        )
    assert repo.list_images(case.case_id) == []


def test_없는_케이스면_image_id를_줘도_저장하지_않는다(repo):
    with pytest.raises(NotFoundError):
        repo.add_image(
            case_id="nope", rel_path="c/1.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u", image_id="i-x"
        )
    assert repo.get_image("i-x") is None


@pytest.mark.parametrize(
    "bad_path",
    ["", "/etc/passwd", "../x.dcm", "a/../../x.dcm", "a//b.dcm", "./a.dcm", "a/./b.dcm", "C:/x.dcm", "a\\b.dcm", "a/b/"],
)
def test_위험한_경로는_거부(repo, case, bad_path):
    with pytest.raises(InvalidValueError):
        repo.add_image(
            case_id=case.case_id, rel_path=bad_path, fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u"
        )
    assert repo.list_images(case.case_id) == []


@pytest.mark.parametrize("sha", ["", "abc", "A" * 64, "g" * 64, "a" * 63, "a" * 65])
def test_sha256_형식이_틀리면_거부(repo, case, sha):
    with pytest.raises(InvalidValueError):
        repo.add_image(case_id=case.case_id, rel_path="a/b.dcm", fmt="dicom", size_bytes=1, sha256=sha, uploader_uid="u")


@pytest.mark.parametrize("size", [-1, 1.5, "10", True, None])
def test_크기가_잘못되면_거부(repo, case, size):
    with pytest.raises(InvalidValueError):
        repo.add_image(case_id=case.case_id, rel_path="a/b.dcm", fmt="dicom", size_bytes=size, sha256=SHA, uploader_uid="u")


def test_list_images는_먼저_올린_것이_먼저이고_케이스별이다(repo, case):
    other = repo.create_case(exam_type="t", registrant_uid="u")
    ids = []
    for n in range(3):
        tick()
        ids.append(
            repo.add_image(
                case_id=case.case_id, rel_path=f"c/{n}.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u"
            ).image_id
        )
    repo.add_image(case_id=other.case_id, rel_path="o/0.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u")
    assert [i.image_id for i in repo.list_images(case.case_id)] == ids
    assert len(repo.list_images(other.case_id)) == 1
    assert repo.list_images("nope") == []


def test_없는_영상은_None(repo):
    assert repo.get_image("nope") is None


# ---------------------------------------------------------------- measurements

DIST = dict(
    kind="distance", coords={"x1": 10, "y1": 20, "x2": 40, "y2": 60}, value=25.0, unit="mm",
    pixel_spacing=(0.5, 0.5), author_uid="u",
)
AREA = dict(
    kind="area", coords={"x": 10, "y": 20, "width": 100, "height": 50}, value=1250.0, unit="mm2",
    width=50.0, height=25.0, pixel_spacing=(0.5, 0.5), author_uid="u",
)


def test_add_measurement_거리를_저장하고_다시_읽는다(repo, image):
    m = repo.add_measurement(image_id=image.image_id, **DIST)
    assert m.measurement_id and m.image_id == image.image_id and m.kind == "distance"
    assert m.coords == {"x1": 10.0, "y1": 20.0, "x2": 40.0, "y2": 60.0}
    assert m.value == 25.0 and m.unit == "mm" and m.width is None and m.height is None
    assert m.pixel_spacing == (0.5, 0.5) and m.author_uid == "u"
    assert m.created_at.tzinfo is not None
    assert repo.list_measurements(image.image_id) == [m]


def test_add_measurement_넓이는_폭과_높이를_함께_저장한다(repo, image):
    m = repo.add_measurement(image_id=image.image_id, **AREA)
    assert (m.width, m.height, m.value, m.unit) == (50.0, 25.0, 1250.0, "mm2")
    assert repo.list_measurements(image.image_id) == [m]


def test_add_measurement_PixelSpacing_없이_픽셀_단위로_저장한다(repo, image):
    m = repo.add_measurement(image_id=image.image_id, **{**DIST, "unit": "px", "pixel_spacing": None})
    got = repo.list_measurements(image.image_id)[0]
    assert got == m and got.pixel_spacing is None and got.unit == "px"


def test_add_measurement_없는_영상이면_NotFound(repo):
    with pytest.raises(NotFoundError):
        repo.add_measurement(image_id="nope", **DIST)


@pytest.mark.parametrize(
    "over",
    [
        {"kind": "angle"},
        {"unit": "cm"},
        {"unit": "mm2"},  # 거리에 넓이 단위
        {"value": 0},
        {"value": -1.0},
        {"value": float("nan")},
        {"value": True},
        {"coords": {"x1": 1, "y1": 2}},
        {"coords": {"x1": 1, "y1": 2, "x2": 3, "y2": -4}},
        {"coords": {"x1": 1, "y1": 2, "x2": 3, "y2": "4"}},
        {"coords": [1, 2, 3, 4]},
        {"width": 5.0, "height": 5.0},  # 거리에는 폭·높이가 없다
        {"pixel_spacing": (0, 0.5)},
        {"pixel_spacing": (0.5,)},
        {"pixel_spacing": "0.5"},
        {"author_uid": ""},
    ],
)
def test_add_measurement_잘못된_값은_거부하고_저장하지_않는다(repo, image, over):
    with pytest.raises((InvalidValueError, ValueError)):
        repo.add_measurement(image_id=image.image_id, **{**DIST, **over})
    assert repo.list_measurements(image.image_id) == []


def test_add_measurement_넓이는_폭_높이가_필요하다(repo, image):
    bad = {k: v for k, v in AREA.items() if k not in ("width", "height")}
    with pytest.raises(InvalidValueError):
        repo.add_measurement(image_id=image.image_id, **bad)
    with pytest.raises(InvalidValueError):
        repo.add_measurement(image_id=image.image_id, **{**AREA, "unit": "mm"})


def test_list_measurements는_만든_순서이고_영상별이다(repo, case, image):
    other = repo.add_image(
        case_id=case.case_id, rel_path=f"{case.case_id}/img2/original.dcm", fmt="dicom", size_bytes=1,
        sha256=SHA, uploader_uid="u",
    )
    ids = []
    for n in range(3):
        tick()
        ids.append(repo.add_measurement(image_id=image.image_id, **{**DIST, "value": 1.0 + n}).measurement_id)
    repo.add_measurement(image_id=other.image_id, **DIST)
    assert [m.measurement_id for m in repo.list_measurements(image.image_id)] == ids
    assert len(repo.list_measurements(other.image_id)) == 1
    assert repo.list_measurements("nope") == []


def test_delete_measurement(repo, image):
    a = repo.add_measurement(image_id=image.image_id, **DIST)
    tick()
    b = repo.add_measurement(image_id=image.image_id, **AREA)
    repo.delete_measurement(a.measurement_id)
    assert [m.measurement_id for m in repo.list_measurements(image.image_id)] == [b.measurement_id]
    with pytest.raises(NotFoundError):
        repo.delete_measurement(a.measurement_id)


def test_측정은_계산_당시_값을_그대로_보관한다(repo, image):
    m = repo.add_measurement(image_id=image.image_id, **DIST)
    got = repo.list_measurements(image.image_id)[0]
    assert got.value == m.value == 25.0 and got.pixel_spacing == (0.5, 0.5)
    got.coords["x1"] = 999.0  # 받은 쪽이 바꿔도 저장된 값은 그대로
    assert repo.list_measurements(image.image_id)[0].coords["x1"] == 10.0


# ---------------------------------------------------------------- annotations


def _box(repo, image, **over):
    args = dict(image_id=image.image_id, x=10, y=20, width=30, height=40, label="opacity", author_uid="u")
    args.update(over)
    return repo.add_annotation(**args)


def test_add_annotation은_원본_픽셀_좌표를_그대로_저장한다(repo, image):
    a = _box(repo, image, x=100.5, y=200.25, width=64, height=32.5)
    got = repo.get_annotation(a.annotation_id)
    assert (got.x, got.y, got.width, got.height) == (100.5, 200.25, 64.0, 32.5)
    assert got.created_at == got.updated_at
    assert got.author_uid == "u" and got.label == "opacity"


def test_x_y_width_height_순서가_바뀌지_않는다(repo, image):
    # 정사각형이 아닌 값으로, 필드가 뒤바뀌는 실수를 잡는다.
    a = _box(repo, image, x=1, y=2, width=3, height=4)
    got = repo.get_annotation(a.annotation_id)
    assert [got.x, got.y, got.width, got.height] == [1, 2, 3, 4]


def test_없는_영상에_박스를_못_붙인다(repo):
    with pytest.raises(NotFoundError):
        repo.add_annotation(image_id="nope", x=0, y=0, width=1, height=1, label="l", author_uid="u")


@pytest.mark.parametrize(
    "kw",
    [
        dict(x=-1),
        dict(y=-0.1),
        dict(width=0),
        dict(height=0),
        dict(width=-5),
        dict(x=float("nan")),
        dict(width=float("inf")),
        dict(x="10"),
        dict(x=True),
        dict(label=""),
        dict(author_uid=""),
    ],
)
def test_잘못된_박스는_거부하고_저장하지_않는다(repo, image, kw):
    with pytest.raises(InvalidValueError):
        _box(repo, image, **kw)
    assert repo.list_annotations(image.image_id) == []


def test_x_y가_0인_박스는_허용(repo, image):
    a = _box(repo, image, x=0, y=0)
    assert (a.x, a.y) == (0.0, 0.0)


def test_update_annotation은_넘긴_항목만_바꾸고_updated_at을_갱신한다(repo, image):
    a = _box(repo, image)
    tick()
    b = repo.update_annotation(a.annotation_id, x=11, label="nodule")
    assert (b.x, b.y, b.width, b.height, b.label) == (11, 20, 30, 40, "nodule")
    assert b.created_at == a.created_at and b.updated_at > a.updated_at
    assert b.author_uid == a.author_uid
    assert repo.get_annotation(a.annotation_id) == b


def test_update_annotation은_바뀐_값으로_다시_검사한다(repo, image):
    a = _box(repo, image)
    with pytest.raises(InvalidValueError):
        repo.update_annotation(a.annotation_id, width=0)
    with pytest.raises(InvalidValueError):
        repo.update_annotation(a.annotation_id, label="")
    assert repo.get_annotation(a.annotation_id) == a  # 그대로


def test_없는_박스의_수정과_삭제는_NotFound(repo):
    with pytest.raises(NotFoundError):
        repo.update_annotation("nope", x=1)
    with pytest.raises(NotFoundError):
        repo.delete_annotation("nope")


def test_delete_annotation(repo, image):
    a = _box(repo, image)
    b = _box(repo, image, x=1)
    repo.delete_annotation(a.annotation_id)
    assert repo.get_annotation(a.annotation_id) is None
    assert [x.annotation_id for x in repo.list_annotations(image.image_id)] == [b.annotation_id]
    with pytest.raises(NotFoundError):  # 두 번 지우면 없는 것
        repo.delete_annotation(a.annotation_id)


def test_list_annotations는_만든_순서이고_영상별이다(repo, case, image):
    other = repo.add_image(case_id=case.case_id, rel_path="c/2.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u")
    ids = []
    for n in range(3):
        tick()
        ids.append(_box(repo, image, x=n).annotation_id)
    _box(repo, other)
    assert [a.annotation_id for a in repo.list_annotations(image.image_id)] == ids
    assert len(repo.list_annotations(other.image_id)) == 1
    assert repo.list_annotations("nope") == []


# ---------------------------------------------------------------- runs


def _run(repo, image, **over):
    args = dict(
        image_id=image.image_id,
        algorithm="median",
        version="1",
        params={"k": 3},
        roi={"x": 1, "y": 2, "width": 3, "height": 4},
        result_path=f"{image.case_id}/{image.image_id}/results/k1.png",
        features={"mean": 1.5, "std": 0.25},
        run_key="k1",
        actor_uid="u",
    )
    args.update(over)
    return repo.add_run(**args)


def test_add_run을_그대로_다시_읽는다(repo, image):
    r = _run(repo, image)
    got = repo.get_run(r.run_id)
    assert got == r
    assert got.params == {"k": 3} and got.features == {"mean": 1.5, "std": 0.25}
    assert got.roi == {"x": 1, "y": 2, "width": 3, "height": 4}


def test_roi가_None이어도_된다(repo, image):
    assert repo.get_run(_run(repo, image, roi=None).run_id).roi is None


def test_없는_영상에_실행기록을_못_남긴다(repo):
    with pytest.raises(NotFoundError):
        repo.add_run(
            image_id="nope", algorithm="a", version="1", params={}, roi=None, result_path="a/b.png",
            features={}, run_key="k", actor_uid="u",
        )


@pytest.mark.parametrize(
    "kw",
    [
        dict(algorithm=""),
        dict(version=""),
        dict(params=[1]),
        dict(roi=[1]),
        dict(features=None),
        dict(result_path="../x.png"),
        dict(result_path="/abs.png"),
        dict(run_key=""),
        dict(actor_uid=""),
    ],
)
def test_잘못된_실행기록은_거부(repo, image, kw):
    with pytest.raises(InvalidValueError):
        _run(repo, image, **kw)
    assert repo.list_runs(image.image_id) == []


def test_find_run은_같은_키의_가장_최근_것(repo, image):
    first = _run(repo, image, run_key="same", features={"mean": 1})
    tick()
    second = _run(repo, image, run_key="same", features={"mean": 2})
    _run(repo, image, run_key="other")
    assert repo.find_run(image.image_id, "same").run_id == second.run_id
    assert first.run_id != second.run_id
    assert repo.find_run(image.image_id, "missing") is None
    assert repo.find_run("nope", "same") is None


def test_list_runs는_최신이_먼저이고_limit을_지킨다(repo, image):
    ids = []
    for n in range(3):
        tick()
        ids.append(_run(repo, image, run_key=f"k{n}").run_id)
    assert [r.run_id for r in repo.list_runs(image.image_id)] == ids[::-1]
    assert [r.run_id for r in repo.list_runs(image.image_id, limit=1)] == [ids[2]]
    assert repo.list_runs("nope") == []


def test_없는_실행기록은_None(repo):
    assert repo.get_run("nope") is None


# ---------------------------------------------------------------- notes


def test_add_note와_list_notes(repo, case):
    ids = []
    for body in ["첫째", "둘째", "셋째"]:
        tick()
        ids.append(repo.add_note(case_id=case.case_id, body=body, author_uid="u").note_id)
    notes = repo.list_notes(case.case_id)
    assert [n.note_id for n in notes] == ids
    assert [n.body for n in notes] == ["첫째", "둘째", "셋째"]
    assert repo.list_notes("nope") == []


def test_메모는_케이스별로_따로(repo, case):
    other = repo.create_case(exam_type="t", registrant_uid="u")
    repo.add_note(case_id=case.case_id, body="a", author_uid="u")
    assert repo.list_notes(other.case_id) == []


def test_없는_케이스에_메모를_못_남긴다(repo):
    with pytest.raises(NotFoundError):
        repo.add_note(case_id="nope", body="x", author_uid="u")


@pytest.mark.parametrize("body,author", [("", "u"), ("   ", "u"), ("x", "")])
def test_빈_메모는_거부(repo, case, body, author):
    with pytest.raises(InvalidValueError):
        repo.add_note(case_id=case.case_id, body=body, author_uid=author)
    assert repo.list_notes(case.case_id) == []


def test_메모_본문은_공백을_포함해_그대로_저장된다(repo, case):
    body = "  줄1\n줄2  "
    n = repo.add_note(case_id=case.case_id, body=body, author_uid="u")
    assert repo.list_notes(case.case_id)[0].body == body == n.body


def test_메모의_기본_종류는_memo이고_이전_판과_meta는_비어_있다(repo, case):
    n = repo.add_note(case_id=case.case_id, body="a", author_uid="u")
    assert (n.kind, n.replaces_note_id, n.meta) == ("memo", None, {})
    assert repo.list_notes(case.case_id)[0] == n


@pytest.mark.parametrize("kind", ["memo", "report", "resubmit"])
def test_메모_종류를_저장하고_조회한다(repo, case, kind):
    repo.add_note(case_id=case.case_id, body="a", author_uid="u", kind=kind, meta={"run_ids": ["r1", "r2"]})
    (n,) = repo.list_notes(case.case_id)
    assert n.kind == kind and n.meta == {"run_ids": ["r1", "r2"]}


@pytest.mark.parametrize("kind", ["", "note", None, "MEMO"])
def test_알_수_없는_메모_종류는_거부(repo, case, kind):
    with pytest.raises(InvalidValueError):
        repo.add_note(case_id=case.case_id, body="a", author_uid="u", kind=kind)
    assert repo.list_notes(case.case_id) == []


def test_새_판을_추가해도_이전_판이_남는다(repo, case):
    first = repo.add_note(case_id=case.case_id, body="v1", author_uid="u")
    tick()
    second = repo.add_note(case_id=case.case_id, body="v2", author_uid="u", replaces_note_id=first.note_id)
    notes = repo.list_notes(case.case_id)
    assert [n.body for n in notes] == ["v1", "v2"]
    assert [n.replaces_note_id for n in notes] == [None, first.note_id]
    assert second.replaces_note_id == first.note_id


def test_다른_케이스나_없는_글이나_다른_종류는_이전_판으로_지정할_수_없다(repo, case):
    other = repo.create_case(exam_type="t", registrant_uid="u")
    foreign = repo.add_note(case_id=other.case_id, body="x", author_uid="u")
    mine = repo.add_note(case_id=case.case_id, body="y", author_uid="u")
    for bad, kind in [(foreign.note_id, "memo"), ("nope", "memo"), ("a/b", "memo"), (mine.note_id, "report")]:
        with pytest.raises(InvalidValueError):
            repo.add_note(case_id=case.case_id, body="z", author_uid="u", kind=kind, replaces_note_id=bad)
    assert [n.body for n in repo.list_notes(case.case_id)] == ["y"]


def test_meta를_바꿔도_저장된_값은_그대로(repo, case):
    meta = {"run_ids": ["r1"]}
    n = repo.add_note(case_id=case.case_id, body="a", author_uid="u", kind="report", meta=meta)
    meta["run_ids"].append("r2")
    n.meta["run_ids"].append("r3")
    assert repo.list_notes(case.case_id)[0].meta == {"run_ids": ["r1"]}


def test_meta가_dict가_아니면_거부(repo, case):
    with pytest.raises(InvalidValueError):
        repo.add_note(case_id=case.case_id, body="a", author_uid="u", meta=["x"])  # type: ignore[arg-type]


# ---------------------------------------------------------------- 격리·불변


def test_돌려받은_레코드는_바꿀_수_없다(repo, case):
    with pytest.raises(FrozenInstanceError):
        case.status = "completed"  # type: ignore[misc]


def test_돌려받은_dict를_바꿔도_저장된_값은_그대로(repo, image):
    r = _run(repo, image)
    r.params["k"] = 999
    r.features["mean"] = -1
    r.roi["x"] = 999
    again = repo.get_run(r.run_id)
    assert again.params == {"k": 3} and again.features == {"mean": 1.5, "std": 0.25} and again.roi["x"] == 1
    again.params["extra"] = 1
    assert "extra" not in repo.get_run(r.run_id).params


def test_넘겨준_dict를_나중에_바꿔도_저장된_값은_그대로(repo, image):
    params = {"k": 3}
    r = _run(repo, image, params=params)
    params["k"] = 0
    assert repo.get_run(r.run_id).params == {"k": 3}


# ---------------------------------------------------------------- 존재할 수 없는 ID
# 화면에서 ID를 입력값으로 받을 수 있으므로, 이상한 ID도 "없는 ID"처럼 다뤄야 한다.
# (진짜 Firestore는 '/'가 든 ID를 경로로 해석해 오류가 나거나 다른 경로의 문서를 읽는다.)

BAD_IDS = [
    pytest.param("", id="빈값"),
    pytest.param("a/b", id="a-b"),
    pytest.param("a/b/c", id="a-b-c"),
    pytest.param("/", id="슬래시"),
    pytest.param("..", id="점점"),
    pytest.param(".", id="점"),
    pytest.param("__x__", id="예약이름"),
    pytest.param("a" * 1501, id="너무김"),
]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_존재할_수_없는_ID로_조회하면_None(repo, bad):
    assert repo.get_user(bad) is None
    assert repo.get_case(bad) is None
    assert repo.get_image(bad) is None
    assert repo.get_annotation(bad) is None
    assert repo.get_run(bad) is None


@pytest.mark.parametrize("bad", BAD_IDS)
def test_존재할_수_없는_ID로_목록을_조회하면_빈_목록(repo, bad):
    assert repo.list_images(bad) == []
    assert repo.list_annotations(bad) == []
    assert repo.list_measurements(bad) == []
    assert repo.list_runs(bad) == []
    assert repo.find_run(bad, "k") is None
    assert repo.list_notes(bad) == []
    assert repo.list_history(bad) == []


@pytest.mark.parametrize("bad", BAD_IDS)
def test_존재할_수_없는_ID로_수정_삭제_추가하면_NotFound(repo, bad):
    with pytest.raises(NotFoundError):
        repo.change_status(bad, to_status=STATUS_ASSIGNED, actor_uid="a", event="e")
    with pytest.raises(NotFoundError):
        repo.update_annotation(bad, x=1)
    with pytest.raises(NotFoundError):
        repo.delete_annotation(bad)
    with pytest.raises(NotFoundError):
        repo.delete_measurement(bad)
    with pytest.raises(NotFoundError):
        repo.add_measurement(image_id=bad, **DIST)
    with pytest.raises(NotFoundError):
        repo.add_image(case_id=bad, rel_path="a/b.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u")
    with pytest.raises(NotFoundError):
        repo.add_note(case_id=bad, body="x", author_uid="u")
    with pytest.raises(NotFoundError):
        repo.add_annotation(image_id=bad, x=0, y=0, width=1, height=1, label="l", author_uid="u")
    with pytest.raises(NotFoundError):
        repo.add_run(
            image_id=bad, algorithm="a", version="1", params={}, roi=None, result_path="r.png",
            features={}, run_key="k", actor_uid="u",
        )


@pytest.mark.parametrize("bad", BAD_IDS)
def test_uid가_문서_ID로_쓸_수_없는_값이면_put_user는_거부(repo, bad):
    with pytest.raises(InvalidValueError):
        repo.put_user(bad, "a@x.com", "admin")


def test_슬래시가_든_ID가_다른_경로의_문서를_읽지_않는다(repo, case):
    # "<case_id>/x/y"는 진짜 Firestore에서 cases/<case_id>/x/y(하위 문서)로 해석된다.
    assert repo.get_case(f"{case.case_id}/x/y") is None
    assert repo.get_case(f"{case.case_id}/x") is None
    assert repo.get_case(case.case_id) == case


# ---------------------------------------------------------------- 질의 조건 값의 길이 (진짜 Firestore는 1500바이트 초과 값으로 질의하면 오류)

LONG = "가" * 400  # 400자지만 UTF-8로 1200바이트. 글자 수가 아니라 바이트로 따진다.


def test_질의에_쓰는_uid와_run_key가_너무_길면_저장_전에_거부(repo, case, image):
    with pytest.raises(InvalidValueError):
        repo.create_case(exam_type="chest_xray", registrant_uid=LONG)
    with pytest.raises(InvalidValueError):
        repo.change_status(case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="e", assignee_uid=LONG)
    with pytest.raises(InvalidValueError):
        _run(repo, image, run_key=LONG)
    # 거부했으므로 아무것도 바뀌지 않았다
    assert repo.get_case(case.case_id) == case
    assert repo.list_runs(image.image_id) == []


def test_조건으로_쓸_수_없는_긴_값으로_조회하면_빈_결과(repo, case, image):
    _run(repo, image)
    assert repo.list_cases(registrant_uid=LONG) == []
    assert repo.list_cases(assignee_uid=LONG) == []
    assert repo.list_cases(status=STATUS_RECEIVED, registrant_uid=LONG) == []
    assert repo.find_run(image.image_id, LONG) is None
    assert repo.find_run(image.image_id, "k1") is not None  # 정상 값은 그대로 찾는다


def test_허용하는_최대_길이의_값은_저장되고_다시_찾을_수_있다(repo):
    edge = "u" * 1000  # 이 저장소가 허용하는 마지막 길이(MAX_QUERY_BYTES)
    saved = repo.create_case(exam_type="chest_xray", registrant_uid=edge)
    assert [c.case_id for c in repo.list_cases(registrant_uid=edge)] == [saved.case_id]
    repo.change_status(saved.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="e", assignee_uid=edge)
    assert [c.case_id for c in repo.list_cases(assignee_uid=edge)] == [saved.case_id]


def test_한도를_1바이트_넘으면_거부(repo):
    with pytest.raises(InvalidValueError):
        repo.create_case(exam_type="chest_xray", registrant_uid="u" * 1001)


def test_긴_ID로_목록을_조회해도_오류_없이_빈_결과(repo):
    for edge in ("a" * 1000, "a" * 1499, "a" * 1500):
        assert repo.get_case(edge) is None
        assert repo.list_images(edge) == []
        assert repo.list_notes(edge) == []
        assert repo.list_cases(registrant_uid=edge) == []


def test_종류를_생략하면_영상_처리로_저장된다(repo, image):
    from app.services.repo import RUN_KIND_IMAGE

    r = _run(repo, image)
    assert r.kind == RUN_KIND_IMAGE
    assert repo.get_run(r.run_id).kind == RUN_KIND_IMAGE


def test_AI_추론_종류로_저장하고_목록에서_구분한다(repo, image):
    from app.services.repo import RUN_KIND_AI, RUN_KIND_IMAGE

    a = _run(repo, image, run_key="a", kind=RUN_KIND_AI)
    b = _run(repo, image, run_key="b")
    kinds = {r.run_id: r.kind for r in repo.list_runs(image.image_id)}
    assert kinds == {a.run_id: RUN_KIND_AI, b.run_id: RUN_KIND_IMAGE}


@pytest.mark.parametrize("kind", ["", "other", None])
def test_알_수_없는_종류는_거부(repo, image, kind):
    with pytest.raises(InvalidValueError):
        _run(repo, image, kind=kind)
    assert repo.list_runs(image.image_id) == []


@pytest.mark.parametrize("empty", [None, ""])
def test_AI_추론_기록은_결과_경로_없이_저장된다(repo, image, empty):
    from app.services.repo import RUN_KIND_AI

    r = _run(repo, image, kind=RUN_KIND_AI, result_path=empty, roi=None)
    got = repo.get_run(r.run_id)
    assert got == r and got.result_path == "" and got.kind == RUN_KIND_AI


@pytest.mark.parametrize("empty", [None, ""])
def test_영상_처리_기록은_결과_경로가_없으면_거부(repo, image, empty):
    with pytest.raises(InvalidValueError):
        _run(repo, image, result_path=empty)
    assert repo.list_runs(image.image_id) == []


@pytest.mark.parametrize("bad", ["../x.png", "/abs.png", "a\\b.png"])
def test_AI_추론_기록도_결과_경로를_적으면_같은_규칙으로_검사한다(repo, image, bad):
    from app.services.repo import RUN_KIND_AI

    with pytest.raises(InvalidValueError):
        _run(repo, image, kind=RUN_KIND_AI, result_path=bad)
    assert repo.list_runs(image.image_id) == []


# ---------------------------------------------------------------- 케이스 삭제와 삭제 기록


def _fill_case(repo, case_id, img="img1"):
    """케이스 하나에 영상·박스·측정·실행 기록·메모·상태 이력을 하나씩 더 붙인다."""
    image = repo.add_image(
        case_id=case_id, rel_path=f"{case_id}/{img}/original.dcm", fmt="dicom", size_bytes=1, sha256=SHA,
        uploader_uid="u",
    )
    repo.add_annotation(image_id=image.image_id, x=1, y=2, width=3, height=4, label="l", author_uid="u")
    repo.add_measurement(image_id=image.image_id, **DIST)
    _run(repo, image)
    repo.add_note(case_id=case_id, body="memo", author_uid="u")
    repo.change_status(case_id, to_status="assigned", actor_uid="adm", event="assign", assignee_uid="rv")
    return image


def test_delete_case는_딸린_문서를_모두_지우고_수를_돌려준다(repo, case):
    image = _fill_case(repo, case.case_id)
    counts = repo.delete_case(case.case_id)
    assert counts == {
        "images": 1, "annotations": 1, "measurements": 1, "runs": 1, "notes": 1, "history": 2,  # 등록 + 배정
    }
    assert repo.get_case(case.case_id) is None
    assert repo.get_image(image.image_id) is None
    assert repo.list_images(case.case_id) == []
    assert repo.list_annotations(image.image_id) == []
    assert repo.list_measurements(image.image_id) == []
    assert repo.list_runs(image.image_id) == []
    assert repo.list_notes(case.case_id) == []
    assert repo.list_history(case.case_id) == []


def test_delete_case는_다른_케이스를_건드리지_않는다(repo, case):
    _fill_case(repo, case.case_id)
    other = repo.create_case(exam_type="chest_xray", registrant_uid="u-reg")
    other_image = _fill_case(repo, other.case_id, img="img2")
    repo.delete_case(case.case_id)
    assert repo.get_case(other.case_id) is not None
    assert len(repo.list_images(other.case_id)) == 1
    assert len(repo.list_annotations(other_image.image_id)) == 1
    assert len(repo.list_measurements(other_image.image_id)) == 1
    assert len(repo.list_runs(other_image.image_id)) == 1
    assert len(repo.list_notes(other.case_id)) == 1
    assert len(repo.list_history(other.case_id)) == 2


def test_delete_case_빈_케이스도_지운다(repo, case):
    assert repo.delete_case(case.case_id) == {
        "images": 0, "annotations": 0, "measurements": 0, "runs": 0, "notes": 0, "history": 1,
    }
    assert repo.get_case(case.case_id) is None


@pytest.mark.parametrize("bad", ["nope", "", "a/b"])
def test_delete_case_없는_케이스는_NotFoundError(repo, bad):
    with pytest.raises(NotFoundError):
        repo.delete_case(bad)


def test_삭제_기록은_최신이_먼저이고_limit을_지킨다(repo):
    for n in range(3):
        repo.add_deletion(
            case_id=f"c{n}", exam_type="chest_xray", status="received", registrant_uid="u",
            reason=f"r{n}", counts={"images": n, "files": n}, actor_uid="adm",
        )
        tick()
    records = repo.list_deletions()
    assert [r.case_id for r in records] == ["c2", "c1", "c0"]
    assert records[0].counts == {"images": 2, "files": 2} and records[0].reason == "r2"
    assert records[0].actor_uid == "adm" and records[0].status == "received" and records[0].deletion_id
    assert [r.case_id for r in repo.list_deletions(limit=1)] == ["c2"]


def test_삭제_기록은_케이스를_지워도_남는다(repo, case):
    repo.add_deletion(
        case_id=case.case_id, exam_type=case.exam_type, status=case.status, registrant_uid=case.registrant_uid,
        reason="정리", counts={}, actor_uid="adm",
    )
    repo.delete_case(case.case_id)
    assert [r.case_id for r in repo.list_deletions()] == [case.case_id]


@pytest.mark.parametrize("field, value", [("reason", ""), ("actor_uid", " "), ("status", "deleted"), ("case_id", "")])
def test_삭제_기록의_잘못된_값은_거부한다(repo, field, value):
    args = dict(
        case_id="c", exam_type="chest_xray", status="received", registrant_uid="u", reason="r", counts={},
        actor_uid="adm",
    )
    with pytest.raises(InvalidValueError):
        repo.add_deletion(**{**args, field: value})
    assert repo.list_deletions() == []
