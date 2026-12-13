"""뷰어 화면 테스트 (Streamlit AppTest): 역할별 버튼, 안내문, 영상이 바뀔 때 캐시가 섞이지 않는지."""

import pytest

from app.services.images import upload_image
from app.services.repo import STATUS_ASSIGNED
from tests.test_case_pages import EMAIL, UID, fake_login, login_as, open_menu, repo  # noqa: F401
from tests.test_images import DICOM

VIEWER = "상세·뷰어"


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


def filter_radio(at, image_id):
    found = [r for r in at.main.radio if r.key == f"vfilter-{image_id}"]
    return found[0] if found else None


def test_검토자는_박스_저장과_보기_필터를_쓸_수_있다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert "저장" in {b.label for b in at.main.button}
    radio = filter_radio(at, images[0].image_id)
    assert radio is not None and not radio.disabled and radio.value == "original"
    assert not at.exception


def test_담당이_아닌_검토자는_케이스가_보이지_않는다(repo, tmp_path):
    case, images = make_case(repo, tmp_path, assignee="other")
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert at.error and "저장" not in {b.label for b in at.main.button}
    assert filter_radio(at, images[0].image_id) is None


def test_등록자는_보기만_가능하고_편집_버튼이_없고_필터는_꺼져_있다(repo, tmp_path):
    case, images = make_case(repo, tmp_path, assignee=None, registrant=UID)
    at = open_viewer(login_as(repo, tmp_path, "uploader"), case.case_id)
    assert "저장" not in {b.label for b in at.main.button}
    assert any("고칠 수 있습니다" in i.value for i in at.info)
    assert filter_radio(at, images[0].image_id).disabled
    assert any("보기 필터는 관리자와 담당 검토자만" in c.value for c in at.caption)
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


def test_보기_필터를_고르면_결과가_이력에_남고_같은_조건이면_기존_결과를_쓴다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    filter_radio(at, images[0].image_id).set_value("clahe").run()
    assert not at.exception and not at.error
    assert any("처리 이력에 저장" in t.value for t in at.toast)
    assert any("보기 필터: 선명하게" in c.value for c in at.caption)
    (run,) = repo.list_runs(images[0].image_id)
    assert run.algorithm == "clahe" and run.params["clip_limit"] == 2.0
    # 원본으로 돌렸다가 다시 고르면 같은 조건이므로 기존 결과를 쓴다
    filter_radio(at, images[0].image_id).set_value("original").run()
    filter_radio(at, images[0].image_id).set_value("clahe").run()
    assert any("기존 결과" in t.value for t in at.toast)
    assert len(repo.list_runs(images[0].image_id)) == 1
    assert repo.list_runs(images[1].image_id) == []


def test_세부_설정을_바꾸면_새_조건으로_다시_실행한다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    filter_radio(at, images[0].image_id).set_value("median").run()
    at.number_input(key="p-k").set_value(5).run()
    assert not at.exception
    runs = repo.list_runs(images[0].image_id)
    assert sorted(r.params["kernel_size"] for r in runs) == [3, 5]


def test_밝기_대비를_바꿔도_필터를_다시_실행하지_않고_다시_적용_버튼을_보여준다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    filter_radio(at, images[0].image_id).set_value("clahe").run()
    level = [s for s in at.main.slider if s.key == f"level-{images[0].image_id}"][0]
    level.set_value(level.value + 5).run()
    assert len(repo.list_runs(images[0].image_id)) == 1  # 슬라이더를 움직일 때마다 이력이 쌓이지 않는다
    assert any("적용할 때의 밝기·대비" in c.value for c in at.caption)
    [b for b in at.main.button if b.label == "지금 밝기·대비로 다시 적용"][0].click().run()
    assert not at.exception and len(repo.list_runs(images[0].image_id)) == 2


def test_필터_결과는_확대를_바꿔도_계속_보인다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    filter_radio(at, images[0].image_id).set_value("otsu").run()
    zoom = [s for s in at.main.slider if s.key == f"zoom-{images[0].image_id}"][0]
    zoom.set_value(1.5).run()
    assert not at.exception
    assert any("보기 필터: 윤곽 나누기" in c.value for c in at.caption)
    assert len(repo.list_runs(images[0].image_id)) == 1


def test_원본과_나란히_비교하면_두_영상을_보여주고_클릭_측정은_쓰지_않는다(repo, tmp_path, monkeypatch):
    from app.pages import viewer as page

    calls = []
    monkeypatch.setattr(page, "_click_image", lambda rgb, **kw: calls.append(kw))
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    filter_radio(at, images[0].image_id).set_value("clahe").run()
    calls.clear()
    at.checkbox(key=f"vcompare-{images[0].image_id}").check().run()
    assert not at.exception and calls == []
    assert {"**원본 (windowing 적용)**", "**결과 · CLAHE**"} <= {m.value for m in at.markdown}
    assert any("비교 보기에서는" in c.value for c in at.caption)


def test_초기화하면_밝기_대비와_확대가_처음_값으로_돌아간다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)
    zoom = [s for s in at.main.slider if s.key == f"zoom-{images[0].image_id}"][0]
    zoom.set_value(2.0).run()
    [b for b in at.main.button if b.label == "초기화"][0].click().run()
    zoom = [s for s in at.main.slider if s.key == f"zoom-{images[0].image_id}"][0]
    assert zoom.value == 1.0 and not at.exception


def test_영상_모서리_글자에_환자_ID는_없고_케이스와_보기_값이_있다(repo, tmp_path, monkeypatch):
    from app.pages import viewer as page

    seen = []
    monkeypatch.setattr(page, "draw_corner_text", lambda rgb, corners: (seen.append(corners), rgb)[1])
    case, images = make_case(repo, tmp_path)
    open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    (corners,) = seen
    text = " ".join(" ".join(v) for v in corners.values())
    assert f"Case {case.case_id[:8]}" in text and "Image 1 / 2" in text and "Filter: None" in text
    assert "Zoom 1.00x" in text and "Spacing 0.140 mm" in text
    assert "test-patient" not in text  # 테스트 DICOM의 환자 ID(test-patient-0001)가 보이면 안 된다


def test_오른쪽_영상_정보와_머리글(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    md = " ".join(m.value for m in at.markdown)
    assert "영상 정보" in md and "PixelSpacing" in md and "0.14 mm" in md
    assert "배정" in md and "흉부 X-ray (PA)" in md  # 상태 배지와 검사 구분
    assert not at.exception


# ---------------------------------------------------------------- 측정 도구 (영상 클릭 → 좌표칸 → 저장)


def set_coords(at, image_id, kind, **values):
    """영상을 클릭한 것처럼 좌표칸을 채운다(클릭 콜백이 채우는 칸과 같다)."""
    prefix = {"x1": "mx1", "y1": "my1", "x2": "mx2", "y2": "my2", "x": "mx", "y": "my", "width": "mw", "height": "mh"}
    for name, v in values.items():
        at.number_input(key=f"{prefix[name]}-{image_id}-{kind}").set_value(v)
    return at.run()


def save_button(at):
    return [b for b in at.main.button if b.label == "측정 저장"][0]


def test_좌표를_찍기_전에는_저장_버튼이_꺼져_있고_안내가_나온다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert save_button(at).disabled
    assert any("차례로 클릭하세요" in c.value for c in at.caption)
    assert not at.exception


def test_영상을_두_번_클릭하면_원본_좌표로_칸이_채워진다():
    def script():
        import streamlit as st

        from app.core.viewer import view_window
        from app.pages.viewer import _on_measure_click

        # 48x64 영상을 900x1200으로 그렸는데 칸이 좁아 450x600으로 보인 경우
        st.session_state["mview-i"] = (view_window(48, 64, 1.0), 900, 1200, 48, 64)
        st.session_state["mclick-i-distance"] = {"x": 0, "y": 0, "width": 450, "height": 600, "unix_time": 1}
        _on_measure_click("i", "distance")
        st.text(repr((st.session_state.get("mfirst-i-distance"), st.session_state.get("mx1-i-distance"))))
        st.session_state["mclick-i-distance"] = {"x": 225, "y": 600, "width": 450, "height": 600, "unix_time": 2}
        _on_measure_click("i", "distance")
        st.text(repr((st.session_state.get("mfirst-i-distance"),
                      [st.session_state.get(f"{p}-i-distance") for p in ("mx1", "my1", "mx2", "my2")])))

    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(script).run()
    assert not at.exception
    assert [t.value for t in at.text] == ["((0.0, 0.0), None)", "(None, [0.0, 0.0, 24.0, 64.0])"]


def test_넓이_모드는_두_모서리로_사각형을_만든다():
    def script():
        import streamlit as st

        from app.core.viewer import view_window
        from app.pages.viewer import _on_measure_click

        st.session_state["mview-i"] = (view_window(48, 64, 1.0), 900, 1200, 48, 64)
        for n, (x, y) in enumerate([(900, 1200), (300, 150)]):  # 오른쪽 아래 → 왼쪽 위 순서로 찍어도 된다
            st.session_state["mclick-i-area"] = {"x": x, "y": y, "width": 900, "height": 1200, "unix_time": n}
            _on_measure_click("i", "area")
        st.text(repr([st.session_state.get(f"{p}-i-area") for p in ("mx", "my", "mw", "mh")]))

    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(script).run()
    assert [t.value for t in at.text] == ["[16.0, 8.0, 32.0, 56.0]"]


def test_검토자에게는_영상이_클릭_부품으로_그려진다(repo, tmp_path, monkeypatch):
    from app.pages import viewer as page

    calls = []
    monkeypatch.setattr(page, "_click_image", lambda rgb, **kw: calls.append((rgb.shape, kw)))
    case, images = make_case(repo, tmp_path)
    open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    ((shape, kw),) = calls
    assert kw["key"] == f"mclick-{images[0].image_id}-distance" and callable(kw["on_click"])
    assert shape == (1200, 900, 3)  # 48x64 영상을 너비 900으로 그린다


def test_등록자에게는_클릭_부품을_쓰지_않는다(repo, tmp_path, monkeypatch):
    from app.pages import viewer as page

    calls = []
    monkeypatch.setattr(page, "_click_image", lambda rgb, **kw: calls.append(kw))
    case, _ = make_case(repo, tmp_path, assignee=None, registrant=UID)
    at = open_viewer(login_as(repo, tmp_path, "uploader"), case.case_id)
    assert calls == [] and not at.exception


def test_검토자가_거리를_저장하면_서버가_계산해_기록하고_목록에_나온다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    at = set_coords(at, images[0].image_id, "distance", x1=0.0, y1=0.0, x2=48.0, y2=0.0)
    assert any("미리보기(초록색)" in c.value for c in at.caption)
    save_button(at).click().run()
    assert not at.exception and not at.error
    got = repo.list_measurements(images[0].image_id)
    assert len(got) == 1 and got[0].kind == "distance" and got[0].unit == "mm" and got[0].author_uid == UID
    assert got[0].value == pytest.approx(48 * 0.14)  # 테스트 DICOM의 PixelSpacing 0.14
    assert any(len(d.value) == 1 for d in at.main.dataframe)  # 측정 목록 표
    assert any("PixelSpacing" in m.value and "0.14" in m.value for m in at.markdown)  # 영상 정보 카드


def test_화면에서_넓이를_저장한다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)
    [r for r in at.main.radio if r.key == f"mkind-{images[0].image_id}"][0].set_value("area").run()
    at = set_coords(at, images[0].image_id, "area", x=0.0, y=0.0, width=48.0, height=50.0)
    # 넓이 사각형은 ROI 통계(원본 픽셀 값)도 보여 준다: 48x50 = 2,400픽셀
    assert any("ROI 통계" in m.value and "평균" in m.value and "픽셀 수 `2,400`" in m.value for m in at.markdown)
    save_button(at).click().run()
    assert not at.exception and not at.error
    (m,) = repo.list_measurements(images[0].image_id)
    assert m.kind == "area" and m.unit == "mm2" and m.value == pytest.approx(48 * 0.14 * 50 * 0.14)
    # 저장하면 찍던 좌표를 비우고, 저장된 측정은 목록에 나온다
    assert at.number_input(key=f"mx-{images[0].image_id}-area").value is None
    assert save_button(at).disabled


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
    at = set_coords(at, img.image_id, "distance", x1=0.0, y1=0.0, x2=48.0, y2=0.0)
    save_button(at).click().run()
    (m,) = repo.list_measurements(img.image_id)
    assert m.unit == "px" and m.pixel_spacing is None and m.value == pytest.approx(48.0)
    assert not at.exception


def test_확대_배율을_바꿔도_측정_목록_값은_그대로다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    at = set_coords(at, images[0].image_id, "distance", x1=0.0, y1=0.0, x2=48.0, y2=0.0)
    save_button(at).click().run()
    before = repo.list_measurements(images[0].image_id)
    assert len(before) == 1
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
    open_menu(at, "케이스 목록")
    open_menu(at, VIEWER)
    assert not at.exception
    assert at.main.selectbox[0].value == images[1].image_id


def test_검사_구분과_DICOM_촬영_방향이_다르면_알려준다(repo, tmp_path):
    import io

    import numpy as np

    from app.services.storage import FileStorage
    from tests.conftest import build_dataset

    case = repo.create_case(exam_type="chest_xray_pa", registrant_uid="x")
    buf = io.BytesIO()
    build_dataset(np.zeros((64, 48), dtype=np.uint16), ViewPosition="AP").save_as(buf, enforce_file_format=True)
    upload_image(
        repo, FileStorage(tmp_path / "uploads"), {"uid": "a", "role": "admin"}, case_id=case.case_id,
        filename="v.dcm", data=buf.getvalue(),
    )
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)
    assert any("검사 구분(PA)과 DICOM 촬영 방향(AP)이 다릅니다" in c.value for c in at.caption)
    assert not at.exception
