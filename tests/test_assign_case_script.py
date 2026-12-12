"""scripts/assign_case.py 테스트: 상태 변경 화면이 생기기 전 임시 배정 스크립트의 조건 검사."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import assign_case  # noqa: E402

from app.services.repo import STATUS_ASSIGNED, STATUS_RECEIVED  # noqa: E402
from tests.fakes.memory_repo import InMemoryRepo  # noqa: E402


@pytest.fixture
def repo():
    r = InMemoryRepo()
    r.put_user("r1", "rev@x.com", "reviewer")
    r.put_user("u1", "up@x.com", "uploader")
    return r


def new_case(repo, images=1):
    case = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    for n in range(images):
        repo.add_image(case_id=case.case_id, rel_path=f"{case.case_id}/{n}/original.dcm", fmt="dicom",
                       size_bytes=1, sha256="a" * 64, uploader_uid="u1")
    return case


def test_접수_케이스를_검토자에게_배정하고_이력을_남긴다(repo):
    case = new_case(repo)
    saved = assign_case.assign(repo, case.case_id, "r1")
    assert (saved.status, saved.assignee_uid) == (STATUS_ASSIGNED, "r1")
    last = repo.list_history(case.case_id)[-1]
    assert (last.event, last.from_status, last.to_status, last.actor_uid) == (
        "assign", STATUS_RECEIVED, STATUS_ASSIGNED, "script:assign_case")


def test_영상이_없으면_거부(repo):
    case = new_case(repo, images=0)
    with pytest.raises(assign_case.AssignError, match="영상"):
        assign_case.assign(repo, case.case_id, "r1")
    assert repo.get_case(case.case_id).status == STATUS_RECEIVED


@pytest.mark.parametrize("uid", ["u1", "nobody"])
def test_검토자가_아니면_거부(repo, uid):
    case = new_case(repo)
    with pytest.raises(assign_case.AssignError, match="검토자"):
        assign_case.assign(repo, case.case_id, uid)


def test_이미_배정된_케이스나_없는_케이스는_거부(repo):
    case = new_case(repo)
    assign_case.assign(repo, case.case_id, "r1")
    with pytest.raises(assign_case.AssignError, match="접수 상태"):
        assign_case.assign(repo, case.case_id, "r1")
    with pytest.raises(assign_case.AssignError, match="찾을 수 없습니다"):
        assign_case.assign(repo, "nope", "r1")
