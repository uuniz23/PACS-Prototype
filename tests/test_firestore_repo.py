"""FirestoreRepo에만 해당하는 테스트. (공통 행동은 test_repo_contract.py)

가짜 Firestore(tests/fakes/fake_firestore.py)를 쓰므로 키·네트워크 없이 돈다.
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.services.firestore_repo import FirestoreRepo
from app.services.repo import STATUS_ASSIGNED
from tests.fakes import fake_firestore
from tests.fakes.fake_firestore import FAKE_SDK, FakeFirestore, FakeFirestoreError

ROOT = Path(__file__).resolve().parents[1]
SHA = "b" * 64


@pytest.fixture
def db() -> FakeFirestore:
    return FakeFirestore()


@pytest.fixture
def repo(db) -> FirestoreRepo:
    return FirestoreRepo(db, sdk=FAKE_SDK)


# ---------------------------------------------------------------- 저장되는 모양 (design.md 3절)


def test_저장되는_문서의_컬렉션과_필드(repo, db):
    c = repo.create_case(exam_type="chest_xray", registrant_uid="u1")
    img = repo.add_image(case_id=c.case_id, rel_path="a/b.dcm", fmt="dicom", size_bytes=5, sha256=SHA, uploader_uid="u1")
    ann = repo.add_annotation(image_id=img.image_id, x=1, y=2, width=3, height=4, label="l", author_uid="u1")
    run = repo.add_run(
        image_id=img.image_id, algorithm="a", version="1", params={}, roi=None, result_path="r/x.png",
        features={}, run_key="k", actor_uid="u1",
    )
    note = repo.add_note(case_id=c.case_id, body="b", author_uid="u1")
    repo.put_user("u1", "a@x.com", "admin")

    assert set(db.raw("cases")[c.case_id]) == {
        "case_id", "exam_type", "status", "registrant_uid", "assignee_uid", "verdict", "created_at", "updated_at",
    }
    assert set(db.raw("images")[img.image_id]) == {
        "image_id", "case_id", "rel_path", "fmt", "size_bytes", "sha256", "uploader_uid", "created_at",
    }
    assert set(db.raw("annotations")[ann.annotation_id]) == {
        "annotation_id", "image_id", "x", "y", "width", "height", "label", "author_uid", "created_at", "updated_at",
    }
    assert set(db.raw("runs")[run.run_id]) == {
        "run_id", "image_id", "algorithm", "version", "params", "roi", "result_path", "features", "run_key",
        "actor_uid", "created_at", "kind",
    }
    assert set(db.raw("notes")[note.note_id]) == {
        "note_id", "case_id", "body", "author_uid", "created_at", "kind", "replaces_note_id", "meta",
    }
    m = repo.add_measurement(
        image_id=img.image_id, kind="distance", coords={"x1": 0, "y1": 0, "x2": 3, "y2": 4}, value=2.5, unit="mm",
        pixel_spacing=(0.5, 0.5), author_uid="u1",
    )
    assert set(db.raw("measurements")[m.measurement_id]) == {
        "measurement_id", "image_id", "kind", "coords", "value", "unit", "width", "height", "pixel_spacing",
        "author_uid", "created_at",
    }
    assert set(db.raw("users")["u1"]) == {"uid", "email", "role", "created_at"}
    (hist,) = db.raw("history").values()
    assert set(hist) == {
        "case_id", "event", "from_status", "to_status", "actor_uid", "reason", "verdict", "created_at",
    }


def test_판정_필드가_없는_예전_문서도_None으로_읽는다(repo, db):
    # 판정 필드를 추가하기 전에 저장된 케이스·기록(Firestore에 이미 있는 것)도 오류 없이 읽혀야 한다.
    c = repo.create_case(exam_type="t", registrant_uid="u")
    del db._data["cases"][c.case_id]["verdict"]  # raw()는 복사본이라 내부 저장소를 직접 고친다
    for doc in db._data["history"].values():
        del doc["verdict"]
    assert repo.get_case(c.case_id).verdict is None
    assert repo.list_history(c.case_id)[0].verdict is None

    out = repo.change_status(
        c.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", expected_status="received",
    )
    assert out.verdict is None


def test_문서_ID는_레코드_ID와_같다(repo, db):
    c = repo.create_case(exam_type="t", registrant_uid="u")
    assert list(db.raw("cases")) == [c.case_id]
    assert db.raw("cases")[c.case_id]["case_id"] == c.case_id


def test_prefix를_주면_그_이름의_컬렉션에만_쓴다(db):
    repo = FirestoreRepo(db, prefix="test_ab12_", sdk=FAKE_SDK)
    c = repo.create_case(exam_type="t", registrant_uid="u")
    assert db.raw("cases") == {}  # 진짜 이름의 컬렉션은 비어 있다
    assert list(db.raw("test_ab12_cases")) == [c.case_id]
    assert "test_ab12_history" in repo.collection_names and len(repo.collection_names) == 10
    assert "test_ab12_deletions" in repo.collection_names
    assert FirestoreRepo(db, sdk=FAKE_SDK).get_case(c.case_id) is None


def test_시각은_평범한_UTC_datetime으로_돌려준다(repo):
    c = repo.create_case(exam_type="t", registrant_uid="u")
    got = repo.get_case(c.case_id)
    # 가짜는 진짜처럼 하위 클래스(FakeTimestamp)를 돌려준다. Repo는 평범한 datetime으로 바꿔 줘야 한다.
    assert type(got.created_at) is datetime
    assert got.created_at.tzinfo == timezone.utc


def test_시간대_없는_시각은_저장_단계에서_막힌다(db):
    with pytest.raises(FakeFirestoreError):
        db.collection("x").document("a").set({"t": datetime(2026, 1, 1)})


# ---------------------------------------------------------------- 원자성


def test_상태변경_중_history_쓰기가_실패하면_케이스도_바뀌지_않는다(repo, monkeypatch):
    c = repo.create_case(exam_type="t", registrant_uid="u")
    real_set = fake_firestore.FakeTransaction.set

    def boom(self, ref, data):
        raise RuntimeError("네트워크 오류 흉내")

    monkeypatch.setattr(fake_firestore.FakeTransaction, "set", boom)
    with pytest.raises(RuntimeError):
        repo.change_status(c.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign")
    monkeypatch.setattr(fake_firestore.FakeTransaction, "set", real_set)

    assert repo.get_case(c.case_id) == c
    assert len(repo.list_history(c.case_id)) == 1


def test_케이스_등록_중_실패하면_케이스도_history도_남지_않는다(repo, db, monkeypatch):
    calls = []
    real_set = fake_firestore.FakeBatch.set

    def flaky(self, ref, data):
        calls.append(1)
        if len(calls) == 2:  # history를 쓰려는 순간
            raise RuntimeError("실패 흉내")
        real_set(self, ref, data)

    monkeypatch.setattr(fake_firestore.FakeBatch, "set", flaky)
    with pytest.raises(RuntimeError):
        repo.create_case(exam_type="t", registrant_uid="u")
    assert db.raw("cases") == {} and db.raw("history") == {}


# ---------------------------------------------------------------- 색인 / 질의 모양


def test_가짜는_where와_order_by를_같이_쓰면_거부한다(db):
    # 가짜가 "복합 색인이 필요한 질의"를 실제로 잡아내는지 확인한다.
    q = db.collection("cases").where(filter=FAKE_SDK.FieldFilter("status", "==", "x")).order_by("created_at")
    with pytest.raises(FakeFirestoreError):
        list(q.stream())


def test_가짜는_위치인자_where를_거부한다(db):
    with pytest.raises(FakeFirestoreError):
        db.collection("cases").where("status", "==", "x")


def test_모든_목록_조회가_색인_없이_동작한다(repo):
    # 가짜가 복합 색인이 필요한 질의를 막으므로, 아래가 오류 없이 끝나면 통과다.
    c = repo.create_case(exam_type="t", registrant_uid="r")
    img = repo.add_image(case_id=c.case_id, rel_path="a/b.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="r")
    repo.list_cases()
    repo.list_cases(status="received")
    repo.list_cases(status="received", assignee_uid="x", registrant_uid="r", limit=5)
    repo.list_users()
    repo.list_images(c.case_id)
    repo.list_annotations(img.image_id)
    repo.list_runs(img.image_id)
    repo.find_run(img.image_id, "k")
    repo.list_notes(c.case_id)
    repo.list_history(c.case_id)


def test_저장할_수_없는_값은_가짜가_막는다(repo):
    c = repo.create_case(exam_type="t", registrant_uid="u")
    img = repo.add_image(case_id=c.case_id, rel_path="a/b.dcm", fmt="dicom", size_bytes=1, sha256=SHA, uploader_uid="u")
    with pytest.raises(FakeFirestoreError):
        repo.add_run(
            image_id=img.image_id, algorithm="a", version="1", params={"s": {1, 2}}, roi=None,
            result_path="r.png", features={}, run_key="k", actor_uid="u",
        )


# ---------------------------------------------------------------- import 규칙


def _module_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:  # 함수 안의 import는 보지 않는다
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


@pytest.mark.parametrize("rel", ["app/services/firestore_repo.py", "app/services/firebase_client.py"])
def test_SDK와_streamlit은_처음_쓸_때만_불러온다(rel):
    # 이 파일들이 SDK 없는 환경(CI, 키 없는 PC의 pytest)에서도 import되어야 한다.
    assert not ({"firebase_admin", "google", "streamlit"} & _module_level_imports(ROOT / rel)), rel
