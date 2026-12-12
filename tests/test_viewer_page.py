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


# ---------------------------------------------------------------- 측정 도구


def test_검토자가_거리를_저장하면_서버가_계산해_기록하고_목록에_나온다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    # 기본값: 점 1 (0, 0), 점 2 (100 → 영상 가로 48로 제한되어 48, 0)
    [b for b in at.main.button if b.label == "측정 저장"][0].click().run()
    assert not at.exception and not at.error
    got = repo.list_measurements(images[0].image_id)
    assert len(got) == 1 and got[0].kind == "distance" and got[0].unit == "mm" and got[0].author_uid == UID
    assert got[0].value == pytest.approx(48 * 0.14)  # 테스트 DICOM의 PixelSpacing 0.14
    assert any(len(d.value) == 1 for d in at.main.dataframe)  # 측정 목록 표
    assert any("PixelSpacing" in c.value and "0.14" in c.value for c in at.caption)


def test_화면에서_넓이를_저장한다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)
    [r for r in at.main.radio if r.key == f"mkind-{images[0].image_id}"][0].set_value("area").run()
    [b for b in at.main.button if b.label == "측정 저장"][0].click().run()
    assert not at.exception and not at.error
    (m,) = repo.list_measurements(images[0].image_id)
    assert m.kind == "area" and m.unit == "mm2" and m.value == pytest.approx(48 * 0.14 * 50 * 0.14)  # 기본 폭은 영상 가로(48)로 제한


def test_등록자는_측정_저장_삭제_버튼이_없고_저장된_측정은_볼_수_있다(repo, tmp_path):
    case, images = make_case(repo, tmp_path, assignee=None, registrant=UID)
    repo.add_measurement(
        image_id=images[0].image_id, kind="distance", coords={"x1": 0, "y1": 0, "x2": 10, "y2": 0}, value=1.4,
        unit="mm", pixel_spacing=(0.14, 0.14), author_uid="a",
    )
    at = open_viewer(login_as(repo, tmp_path, "uploader"), case.case_id)
    labels = {b.label for b in at.main.button}
    assert not {"측정 저장", "측정 삭제"} & labels
    assert any("추가·삭제할 수 있습니다" in i.value for i in at.info)
    assert any(len(d.value) == 1 for d in at.main.dataframe)
    assert not at.exception


def test_담당_검토자는_측정을_삭제할_수_있다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    m = repo.add_measurement(
        image_id=images[0].image_id, kind="distance", coords={"x1": 0, "y1": 0, "x2": 10, "y2": 0}, value=1.4,
        unit="mm", pixel_spacing=(0.14, 0.14), author_uid="a",
    )
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    [b for b in at.main.button if b.label == "측정 삭제"][0].click().run()
    assert not at.exception and repo.list_measurements(images[0].image_id) == []


def test_PixelSpacing이_없는_영상은_안내하고_픽셀_단위로_저장한다(repo, tmp_path):
    import io

    import numpy as np

    from app.services.storage import FileStorage
    from tests.conftest import build_dataset

    case = repo.create_case(exam_type="chest_xray_pa", registrant_uid="x")
    case = repo.change_status(case.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", assignee_uid=UID)
    buf = io.BytesIO()
    build_dataset(np.zeros((64, 48), dtype=np.uint16), PixelSpacing=None).save_as(buf, enforce_file_format=True)
    img = upload_image(
        repo, FileStorage(tmp_path / "uploads"), {"uid": "a", "role": "admin"}, case_id=case.case_id,
        filename="n.dcm", data=buf.getvalue(),
    ).image
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert any("실제 크기를 알 수 없어 픽셀 단위로 표시합니다" in w.value for w in at.warning)
    [b for b in at.main.button if b.label == "측정 저장"][0].click().run()
    (m,) = repo.list_measurements(img.image_id)
    assert m.unit == "px" and m.pixel_spacing is None and m.value == pytest.approx(48.0)
    assert not at.exception


def test_확대_배율을_바꿔도_측정_목록_값은_그대로다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    [b for b in at.main.button if b.label == "측정 저장"][0].click().run()
    before = repo.list_measurements(images[0].image_id)
    zoom = [s for s in at.main.slider if s.key == f"zoom-{images[0].image_id}"][0]
    zoom.set_value(2.5).run()
    assert not at.exception
    assert repo.list_measurements(images[0].image_id) == before


# ---------------------------------------------------------------- 확대·보이는 위치, 영상 선택 유지


def sliders(at, prefix, image_id):
    return [s for s in at.main.slider if s.key == f"{prefix}-{image_id}"]


def test_확대하면_보이는_위치_슬라이더와_영역_안내가_나온다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert not sliders(at, "panx", images[0].image_id)  # 원래 크기에서는 위치 슬라이더가 없다
    sliders(at, "zoom", images[0].image_id)[0].set_value(2.0).run()
    assert not at.exception
    assert sliders(at, "panx", images[0].image_id) and sliders(at, "pany", images[0].image_id)
    assert any("확대 중" in c.value for c in at.caption)
    sliders(at, "panx", images[0].image_id)[0].set_value(0).run()
    assert not at.exception
    assert any("가로 0–" in c.value for c in at.caption if "확대 중" in c.value)


def test_좌표_안내문에_취소선으로_바뀌는_물결표가_없다(repo, tmp_path):
    case, _ = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    coords = [c.value for c in at.caption if "원본 픽셀 기준" in c.value]
    assert coords and all("~" not in v and "가로 0–" in v for v in coords)


def test_다른_화면에_다녀와도_고른_영상이_남아_있다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    at.main.selectbox[0].select(images[1].image_id).run()
    open_menu(at, "📁 케이스 목록")
    open_menu(at, VIEWER)
    assert not at.exception
    assert at.main.selectbox[0].value == images[1].image_id
