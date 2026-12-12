"""검토 화면 테스트 (Streamlit AppTest): 역할별 입력칸, 메모 저장, 리포트 저장, 기록 읽기 횟수.

메모와 리포트 규칙 자체는 tests/test_notes_service.py, tests/test_report_service.py가 확인한다.
여기서는 화면이 역할에 맞게 그려지고, 버튼을 눌렀을 때 저장까지 이어지는지 본다.
"""

from app.services.repo import NOTE_KIND_REPORT, STATUS_ASSIGNED
from tests.test_case_pages import EMAIL, UID, fake_login, login_as, main_buttons, open_menu, repo  # noqa: F401

REVIEW = "✅ 검토"
SHA = "a" * 64


def make_case(repo, assignee=UID, registrant="someone", images=1):
    case = repo.create_case(exam_type="chest_xray_pa", registrant_uid=registrant)
    if assignee:
        case = repo.change_status(case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", assignee_uid=assignee)
    for n in range(images):
        image = repo.add_image(case_id=case.case_id, rel_path=f"{case.case_id}/{n}/original.dcm", fmt="dicom",
                               size_bytes=1, sha256=SHA, uploader_uid="a")
        repo.add_run(image_id=image.image_id, algorithm="median", version="1.0", params={"ksize": 3}, roi=None,
                     result_path="r/x.png", features={"mean": 1.5}, run_key=f"median-{n}", actor_uid=UID,
                     kind="image_processing")
    return case


def open_review(at, case_id):
    at.session_state["selected_case_id"] = case_id
    return open_menu(at, REVIEW)


def test_케이스를_고르지_않으면_안내한다(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, "admin"), REVIEW)
    assert any("케이스를 먼저 골라" in i.value for i in at.info)


def test_담당_검토자는_메모와_리포트를_모두_쓸_수_있다(repo, tmp_path):
    case = make_case(repo)
    at = open_review(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert main_buttons(at, "메모 저장") and main_buttons(at, "리포트 저장")
    assert any("아직 리포트가 없습니다" in i.value for i in at.info)
    assert not at.exception


def test_담당이_아닌_검토자는_케이스가_보이지_않는다(repo, tmp_path):
    case = make_case(repo, assignee="other")
    at = open_review(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert at.error
    assert not main_buttons(at, "메모 저장") and not main_buttons(at, "리포트 저장")


def test_등록자는_메모만_쓰고_리포트는_쓸_수_없다(repo, tmp_path):
    case = make_case(repo, assignee=None, registrant=UID)
    at = open_review(login_as(repo, tmp_path, "uploader"), case.case_id)
    assert main_buttons(at, "메모 저장") and not main_buttons(at, "리포트 저장")
    assert any("관리자와 담당 검토자만" in c.value for c in at.caption)
    assert not at.exception


def test_화면에서_메모를_저장하면_목록에_보인다(repo, tmp_path):
    case = make_case(repo)
    at = open_review(login_as(repo, tmp_path, "reviewer"), case.case_id)
    at.text_area(key=f"memo-body-{case.case_id}").input("폐야 아래쪽 다시 볼 것")
    main_buttons(at, "메모 저장")[0].click().run()
    assert not at.exception
    assert [n.body for n in repo.list_notes(case.case_id)] == ["폐야 아래쪽 다시 볼 것"]
    assert any("폐야 아래쪽 다시 볼 것" in t.value for t in at.text)
    assert main_buttons(at, "수정")


def test_화면에서_리포트를_저장하면_최신_판과_내려받기가_보인다(repo, tmp_path):
    case = make_case(repo)
    at = open_review(login_as(repo, tmp_path, "reviewer"), case.case_id)
    at.text_area(key=f"report-opinion-{case.case_id}").input("특이 소견 없음")
    main_buttons(at, "리포트 저장")[0].click().run()
    assert not at.exception
    reports = [n for n in repo.list_notes(case.case_id) if n.kind == NOTE_KIND_REPORT]
    assert len(reports) == 1 and "특이 소견 없음" in reports[0].body and "median" in reports[0].body
    assert any("최신 판" in c.value for c in at.caption)
    assert any("다시 쓰기" in m.value for m in at.markdown)


def test_리포트_탭은_영상마다_처리_기록을_한_번만_읽는다(repo, tmp_path):
    case = make_case(repo, images=2)
    at = login_as(repo, tmp_path, "reviewer")
    calls = []
    original = repo.list_runs
    repo.list_runs = lambda image_id, *a, **kw: calls.append(image_id) or original(image_id, *a, **kw)
    open_review(at, case.case_id)
    assert not at.exception
    assert len(calls) == 2 and len(set(calls)) == 2  # 영상 2장 × 1번
