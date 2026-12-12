"""뷰어 화면 테스트 (Streamlit AppTest): 역할별 버튼, 안내문, 영상이 바뀔 때 캐시가 섞이지 않는지."""

import pytest

from app.services.images import upload_image
from app.services.repo import STATUS_ASSIGNED
from tests.test_case_pages import EMAIL, UID, fake_login, login_as, open_menu, repo  # noqa: F401
from tests.test_images import DICOM

VIEWER = "🖼️ 상세·뷰어"


def make_case(repo, tmp_path, assignee=UID, registrant="someone"):
    from app.services.storage import FileStorage

    case = repo.create_case(exam_type="chest_xray_pa", registrant_uid=registrant)
    if assignee:
        case = repo.change_status(case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", assignee_uid=assignee)
    storage = FileStorage(tmp_path / "uploads")
    images = [upload_image(repo, storage, {"uid": "a", "role": "admin"}, case_id=case.case_id, filename=f"{n}.dcm", data=DICOM).image for n in range(2)]
    return case, images


def open_viewer(at, case_id):
    at.session_state["selected_case_id"] = case_id
    open_menu(at, VIEWER)
    return at


def test_케이스를_고르지_않으면_안내한다(repo, tmp_path):
    at = login_as(repo, tmp_path, "admin")
    open_menu(at, VIEWER)
    assert any("케이스를 먼저 골라" in i.value for i in at.info)


def test_영상이_없는_케이스는_안내한다(repo, tmp_path):
    case = repo.create_case(exam_type="chest_xray_pa", registrant_uid="x")
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)
    assert any("영상이 없습니다" in i.value for i in at.info)


def test_검토자는_편집과_처리_실행_버튼이_보인다(repo, tmp_path):
    case, _ = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    labels = {b.label for b in at.main.button}
    assert {"저장", "처리 실행"} <= labels
    assert not at.exception


def test_담당이_아닌_검토자는_케이스가_보이지_않는다(repo, tmp_path):
    case, _ = make_case(repo, tmp_path, assignee="other")
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert at.error and not {"저장", "처리 실행"} & {b.label for b in at.main.button}


def test_등록자는_보기만_가능하고_편집_처리_버튼이_없다(repo, tmp_path):
    case, _ = make_case(repo, tmp_path, assignee=None, registrant=UID)
    at = open_viewer(login_as(repo, tmp_path, "uploader"), case.case_id)
    assert not {"저장", "처리 실행"} & {b.label for b in at.main.button}
    assert any("고칠 수 있습니다" in i.value for i in at.info)
    assert not at.exception


def test_영상을_바꾸면_슬라이더가_영상별로_따로_유지된다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)
    keys = {s.key for s in at.main.slider}
    assert f"level-{images[0].image_id}" in keys and f"level-{images[1].image_id}" not in keys
    at.main.selectbox[0].select(images[1].image_id).run()
    keys = {s.key for s in at.main.slider}
    assert f"level-{images[1].image_id}" in keys and f"level-{images[0].image_id}" not in keys
    assert not at.exception


def test_화면에서_처리를_실행하면_이력이_남고_다시_실행하면_기존_결과를_쓴다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    [b for b in at.main.button if b.label == "처리 실행"][0].click().run()
    assert not at.exception and any("이력에 저장" in s.value for s in at.success)
    [b for b in at.main.button if b.label == "처리 실행"][0].click().run()
    assert any("기존 결과" in s.value for s in at.success)
    assert len(repo.list_runs(images[0].image_id)) == 1
    assert repo.list_runs(images[1].image_id) == []


def test_화면에서_박스를_저장하면_다시_불러와도_같다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    [b for b in at.main.button if b.label == "저장"][0].click().run()
    assert not at.exception
    got = repo.list_annotations(images[0].image_id)
    assert [(a.x, a.y, a.width, a.height, a.author_uid) for a in got] == [(0.0, 0.0, 10.0, 10.0, UID)]


def test_처리_결과는_다른_위젯을_움직여도_계속_보인다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    [b for b in at.main.button if b.label == "처리 실행"][0].click().run()
    assert any("최근 실행 결과" in c.value for c in at.caption)
    zoom = [s for s in at.main.slider if s.key == f"zoom-{images[0].image_id}"][0]
    zoom.set_value(1.5).run()
    assert not at.exception
    assert any("최근 실행 결과" in c.value for c in at.caption)
