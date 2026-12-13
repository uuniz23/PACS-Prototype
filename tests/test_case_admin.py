"""관리자 전용 케이스 삭제 서비스 (app/services/case_admin.py)."""

from __future__ import annotations

import pytest

from app.services.case_admin import MAX_REASON_CHARS, CaseAdminError, delete_case, list_deletions
from app.services.permissions import PermissionDenied
from app.services.repo import NOTE_KIND_REPORT
from app.services.storage import FileStorage, StorageIOError, original_path, result_path
from tests.fakes.memory_repo import InMemoryRepo

SHA = "0" * 64
ADMIN = {"uid": "adm", "role": "admin"}
REVIEWER = {"uid": "rv", "role": "reviewer"}
UPLOADER = {"uid": "up", "role": "uploader"}


@pytest.fixture
def repo():
    r = InMemoryRepo()
    r.put_user("adm", "admin@example.com", "admin")
    return r


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


@pytest.fixture
def case(repo, storage):
    """등록자 up, 담당 rv. 영상 1장(원본·처리 결과 파일), 박스, 측정, 실행 기록, 리포트, 상태 이력이 있다."""
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid="up")
    image = repo.add_image(
        case_id=c.case_id, rel_path=original_path(c.case_id, "i1"), fmt="dicom", size_bytes=1, sha256=SHA,
        uploader_uid="up",
    )
    storage.save(original_path(c.case_id, "i1"), b"dicom")
    storage.save(result_path(c.case_id, "i1", "r.png"), b"png")
    repo.add_annotation(image_id=image.image_id, x=1, y=2, width=3, height=4, label="l", author_uid="rv")
    repo.add_run(
        image_id=image.image_id, algorithm="median", version="1", params={}, roi=None,
        result_path=result_path(c.case_id, "i1", "r.png"), features={}, run_key="k", actor_uid="rv",
    )
    repo.add_note(case_id=c.case_id, body="# 리포트", author_uid="rv", kind=NOTE_KIND_REPORT)
    repo.change_status(c.case_id, to_status="assigned", actor_uid="adm", event="assign", assignee_uid="rv")
    return repo.get_case(c.case_id)


def test_관리자는_케이스와_딸린_기록_파일을_모두_지우고_기록을_남긴다(repo, storage, case):
    result = delete_case(repo, storage, ADMIN, case.case_id, confirm_id=f"  {case.case_id} ", reason="  테스트 정리 ")
    assert repo.get_case(case.case_id) is None
    assert not (storage.root / case.case_id).exists()
    assert result.file_error is None
    record = result.record
    assert (record.case_id, record.actor_uid, record.reason, record.status) == (case.case_id, "adm", "테스트 정리", "assigned")
    assert record.counts == {
        "images": 1, "annotations": 1, "measurements": 0, "runs": 1, "notes": 1, "history": 2, "files": 2,
    }
    assert list_deletions(repo, ADMIN) == [record]


@pytest.mark.parametrize("actor", [REVIEWER, UPLOADER, {"uid": "x"}, None], ids=["reviewer", "uploader", "no-role", "none"])
def test_관리자가_아니면_담당이든_등록자든_지울_수_없다(repo, storage, case, actor):
    with pytest.raises(PermissionDenied):
        delete_case(repo, storage, actor, case.case_id, confirm_id=case.case_id, reason="r")
    with pytest.raises(PermissionDenied):
        list_deletions(repo, actor)
    assert repo.get_case(case.case_id) is not None
    assert storage.exists(original_path(case.case_id, "i1"))


@pytest.mark.parametrize("confirm", ["", "wrong", None])
def test_확인_ID가_다르면_지우지_않는다(repo, storage, case, confirm):
    with pytest.raises(CaseAdminError, match="정확히 입력"):
        delete_case(repo, storage, ADMIN, case.case_id, confirm_id=confirm, reason="r")
    assert repo.get_case(case.case_id) is not None and repo.list_deletions() == []


@pytest.mark.parametrize("reason, message", [("", "사유를 적어"), ("   ", "사유를 적어"), ("x" * (MAX_REASON_CHARS + 1), "이하로")])
def test_사유가_없거나_너무_길면_지우지_않는다(repo, storage, case, reason, message):
    with pytest.raises(CaseAdminError, match=message):
        delete_case(repo, storage, ADMIN, case.case_id, confirm_id=case.case_id, reason=reason)
    assert repo.get_case(case.case_id) is not None


@pytest.mark.parametrize("bad", ["nope", "", "a/b", None])
def test_없는_케이스는_찾을_수_없다고_알린다(repo, storage, bad):
    with pytest.raises(CaseAdminError, match="찾을 수 없습니다"):
        delete_case(repo, storage, ADMIN, bad, confirm_id=str(bad), reason="r")


def test_파일이_원래_없어도_기록은_지우고_파일_수는_0(repo, storage, case):
    storage.delete_case_dir(case.case_id)  # 다른 PC에서 올린 영상이라 이 서버엔 파일이 없는 경우
    result = delete_case(repo, storage, ADMIN, case.case_id, confirm_id=case.case_id, reason="r")
    assert repo.get_case(case.case_id) is None
    assert result.record.counts["files"] == 0 and result.file_error is None


def test_파일을_지우다_실패해도_기록은_지우고_이유를_알린다(repo, storage, case, monkeypatch):
    def broken(case_id):
        raise StorageIOError("디스크 오류")

    monkeypatch.setattr(storage, "delete_case_dir", broken)
    result = delete_case(repo, storage, ADMIN, case.case_id, confirm_id=case.case_id, reason="r")
    assert repo.get_case(case.case_id) is None
    assert result.file_error == "디스크 오류" and result.record.counts["files"] == 0


def test_그사이_다른_관리자가_먼저_지웠으면_안내한다(repo, storage, case, monkeypatch):
    original = repo.delete_case

    def first_someone_else(case_id):
        original(case_id)
        return original(case_id)  # 두 번째는 NotFoundError

    monkeypatch.setattr(repo, "delete_case", first_someone_else)
    with pytest.raises(CaseAdminError, match="이미 삭제"):
        delete_case(repo, storage, ADMIN, case.case_id, confirm_id=case.case_id, reason="r")
