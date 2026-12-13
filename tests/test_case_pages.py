"""케이스 등록·목록 화면 테스트 (Streamlit AppTest).

로그인(requests.post)과 저장소(get_repo)를 가짜로 바꾸고, 파일 저장 루트는 임시 폴더를 쓴다.
AppTest는 파일 선택(file_uploader)과 표 행 선택을 흉내 내지 못한다. 업로드 자체는 tests/test_images.py가
서비스 함수로 확인하고, 여기서는 화면이 역할에 맞게 그려지고 등록·검색이 되는지 본다.
"""

import pytest
from streamlit.testing.v1 import AppTest

from app.pages import case as case_page
from app.services import auth, firebase_client
from app.services.repo import STATUS_ASSIGNED
from tests.fakes.memory_repo import InMemoryRepo

UID = "uid-1"
EMAIL = "me@example.com"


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
    return r


def login_as(repo, tmp_path, role):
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
    return at


def main_buttons(at, label):
    """사이드바(로그아웃 등)를 뺀 본문 버튼 중 label인 것."""
    return [b for b in at.main.button if b.label == label]


def open_menu(at, name):
    at.sidebar.radio[0].set_value(name).run()
    assert not at.exception, at.exception
    return at


def test_상세_뷰어_메뉴_이름이_라우트와_같다():
    import streamlit_app

    assert case_page.VIEWER_PAGE in streamlit_app.ROUTES


# ---------------------------------------------------------------- 등록 화면


@pytest.mark.parametrize("role", ["uploader", "admin"])
def test_등록자와_관리자는_화면에서_케이스를_등록한다(repo, tmp_path, role):
    at = open_menu(login_as(repo, tmp_path, role), "케이스 등록")
    at.selectbox[0].set_value("chest_xray_pa")
    main_buttons(at, "등록")[0].click().run()
    assert not at.exception

    cases = repo.list_cases()
    assert len(cases) == 1 and cases[0].registrant_uid == UID
    assert any("등록했습니다" in s.value for s in at.success)
    assert any(cases[0].case_id in c.value for c in at.code)
    # 방금 등록한 케이스가 업로드 칸에 골라져 있다
    assert at.selectbox[1].value == cases[0].case_id


def test_검사_구분을_고르지_않으면_이유를_보여_준다(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, "uploader"), "케이스 등록")
    main_buttons(at, "등록")[0].click().run()
    assert any("검사 구분" in e.value for e in at.error)
    assert repo.list_cases() == []


def test_검토자에게는_등록_폼_대신_안내가_보인다(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, "reviewer"), "케이스 등록")
    assert any("관리자와 등록자만" in i.value for i in at.info)
    assert not main_buttons(at, "등록")


def test_역할이_없으면_등록도_업로드도_안내만_보인다(repo, tmp_path):
    at = open_menu(login_as(repo, tmp_path, None), "케이스 등록")
    assert len(at.info) >= 2
    assert not at.main.button


# ---------------------------------------------------------------- 목록 화면


@pytest.fixture
def three_cases(repo):
    """내가 등록한 것 2건(하나는 r1 담당, AP), 다른 사람이 등록한 것 1건(r2 담당)."""
    for uid, role in [("r1", "reviewer"), ("r2", "reviewer"), ("someone-else", "uploader")]:
        repo.put_user(uid, f"{uid}@example.com", role)
    mine_pa = repo.create_case(exam_type="chest_xray_pa", registrant_uid=UID)
    mine_ap = repo.create_case(exam_type="chest_xray_ap", registrant_uid=UID)
    other = repo.create_case(exam_type="chest_xray_pa", registrant_uid="someone-else")
    repo.change_status(mine_ap.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", assignee_uid="r1")
    repo.change_status(other.case_id, to_status=STATUS_ASSIGNED, actor_uid="a", event="assign", assignee_uid="r2")
    return mine_pa, mine_ap, other


def table_ids(at):
    return set(at.dataframe[0].value["케이스 ID"])


def test_관리자는_전체를_본다(repo, tmp_path, three_cases):
    at = open_menu(login_as(repo, tmp_path, "admin"), "케이스 목록")
    assert table_ids(at) == {c.case_id for c in three_cases}


def test_등록자는_자기가_등록한_것만_본다(repo, tmp_path, three_cases):
    mine_pa, mine_ap, _ = three_cases
    at = open_menu(login_as(repo, tmp_path, "uploader"), "케이스 목록")
    assert table_ids(at) == {mine_pa.case_id, mine_ap.case_id}
    df = at.dataframe[0].value.set_index("케이스 ID")
    assert df.loc[mine_ap.case_id, "상태"] == "배정"  # 상태는 한국어로
    assert df.loc[mine_pa.case_id, "담당자"] == "미배정"


def test_필터로_원하는_케이스만_남는다(repo, tmp_path, three_cases):
    mine_pa, mine_ap, other = three_cases
    at = open_menu(login_as(repo, tmp_path, "admin"), "케이스 목록")

    at.selectbox[0].set_value("chest_xray_ap").run()  # 검사 구분
    assert table_ids(at) == {mine_ap.case_id}

    at.selectbox[0].set_value(None)
    at.selectbox[1].set_value("received").run()  # 상태: 접수
    assert table_ids(at) == {mine_pa.case_id}

    at.selectbox[1].set_value(None)
    at.selectbox[2].set_value("r2").run()  # 담당자
    assert table_ids(at) == {other.case_id}


def test_케이스_ID로_찾는다(repo, tmp_path, three_cases):
    _, mine_ap, _ = three_cases
    at = open_menu(login_as(repo, tmp_path, "admin"), "케이스 목록")
    at.text_input[0].input(mine_ap.case_id).run()
    assert table_ids(at) == {mine_ap.case_id}

    at.text_input[0].input("없는-ID").run()
    assert any("없습니다" in i.value for i in at.info)


def test_볼_권한이_없는_케이스는_ID로도_못_본다(repo, tmp_path, three_cases):
    other = three_cases[2]
    at = open_menu(login_as(repo, tmp_path, "uploader"), "케이스 목록")
    at.text_input[0].input(other.case_id).run()
    assert at.error and not at.dataframe


def test_역할이_없으면_목록_대신_안내(repo, tmp_path, three_cases):
    at = open_menu(login_as(repo, tmp_path, None), "케이스 목록")
    assert at.warning and not at.dataframe


# ---------------------------------------------------------------- 담당자 필터와 사용자 정보


def assignee_options(at):
    return list(at.selectbox[2].options)


def test_관리자는_담당자_필터에서_모든_검토자를_고른다(repo, tmp_path, three_cases):
    at = open_menu(login_as(repo, tmp_path, "admin"), "케이스 목록")
    assert assignee_options(at) == ["전체", "미배정", "r1@example.com", "r2@example.com"]


def test_등록자는_자기_케이스의_담당자만_보고_다른_검토자_이메일은_못_본다(repo, tmp_path, three_cases):
    at = open_menu(login_as(repo, tmp_path, "uploader"), "케이스 목록")
    assert assignee_options(at) == ["전체", "미배정", "r1@example.com"]
    df = at.dataframe[0].value
    assert "r2@example.com" not in set(df["담당자"]) | set(df["등록자"])


def test_관리자가_아니면_전체_사용자_목록을_읽지_않는다(monkeypatch, tmp_path, three_cases, repo):
    calls = []
    original = repo.list_users
    monkeypatch.setattr(repo, "list_users", lambda **kw: calls.append(1) or original(**kw))
    open_menu(login_as(repo, tmp_path, "uploader"), "케이스 목록")
    assert calls == []


# ---------------------------------------------------------------- 관리자: 케이스 삭제


def _by_label(elements, label):
    return [e for e in elements if e.label == label]


def _cells(df) -> set[str]:
    """표의 모든 칸 값(문자열). 출력 문자열은 길면 줄여서 보여 주므로 값을 직접 본다."""
    return {str(v) for v in df.value.astype(str).to_numpy().ravel()}


def _delete_form(at):
    return (
        _by_label(at.selectbox, "지울 케이스")[0],
        _by_label(at.text_input, "확인을 위해 지울 케이스 ID를 그대로 입력하세요")[0],
        _by_label(at.text_input, "삭제 사유")[0],
    )


@pytest.mark.parametrize("role", ["reviewer", "uploader"])
def test_관리자가_아니면_케이스_삭제_영역이_보이지_않는다(repo, tmp_path, role):
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid=UID)
    repo.change_status(c.case_id, to_status=STATUS_ASSIGNED, actor_uid="adm", event="assign", assignee_uid=UID)
    at = login_as(repo, tmp_path, role)  # 내가 등록했거나 담당인 케이스가 목록에 보이는 상태
    assert any(c.case_id in _cells(df) for df in at.dataframe)
    assert not [e for e in at.expander if "케이스 삭제" in e.label]
    assert not main_buttons(at, "케이스 삭제")


def test_관리자는_확인_ID와_사유를_넣어야_케이스를_지운다(repo, tmp_path):
    keep = repo.create_case(exam_type="chest_xray_pa", registrant_uid=UID)
    gone = repo.create_case(exam_type="chest_xray_pa", registrant_uid=UID)
    at = login_as(repo, tmp_path, "admin")
    assert [e for e in at.expander if "케이스 삭제" in e.label]

    target, confirm, reason = _delete_form(at)
    target.set_value(gone.case_id)
    confirm.input("wrong-id")
    reason.input("테스트 정리")
    main_buttons(at, "케이스 삭제")[0].click().run()
    assert any("정확히 입력" in e.value for e in at.error)
    assert repo.get_case(gone.case_id) is not None

    target, confirm, reason = _delete_form(at)
    target.set_value(gone.case_id)
    confirm.input(gone.case_id)
    reason.input("테스트 정리")
    main_buttons(at, "케이스 삭제")[0].click().run()
    assert not at.exception
    assert repo.get_case(gone.case_id) is None and repo.get_case(keep.case_id) is not None
    assert any(f"케이스 {gone.case_id}" in s.value and "삭제했습니다" in s.value for s in at.success)
    # 목록에서 사라지고, 삭제 기록 표에 남는다
    case_table, log_table = (_cells(df) for df in at.dataframe)
    assert gone.case_id not in case_table and keep.case_id in case_table
    assert {gone.case_id, "테스트 정리", EMAIL} <= log_table


def test_케이스를_고르지_않고_지우면_이유를_보여준다(repo, tmp_path):
    repo.create_case(exam_type="chest_xray_pa", registrant_uid=UID)
    at = login_as(repo, tmp_path, "admin")
    main_buttons(at, "케이스 삭제")[0].click().run()
    assert any("지울 케이스를 골라" in e.value for e in at.error)
    assert len(repo.list_cases()) == 1


def test_케이스가_하나도_없어도_관리자는_삭제_기록을_본다(repo, tmp_path):
    repo.add_deletion(
        case_id="old-case", exam_type="chest_xray_pa", status="received", registrant_uid=UID,
        reason="예전 테스트", counts={"images": 1}, actor_uid=UID,
    )
    at = login_as(repo, tmp_path, "admin")
    assert any({"old-case", "예전 테스트"} <= _cells(df) for df in at.dataframe)
    assert not main_buttons(at, "케이스 삭제")  # 지울 케이스가 없으면 폼은 없다


# ---------------------------------------------------------------- 등록 영상 자동 점검 (특화 기능 2)


def _add_image(repo, case, image_id, check_codes):
    return repo.add_image(
        case_id=case.case_id, rel_path=f"{case.case_id}/{image_id}/original.dcm", fmt="dicom", size_bytes=1,
        sha256=(image_id[0] * 64 if image_id[0] in "abcdef" else "a" * 64), uploader_uid="a", image_id=image_id,
        check_codes=check_codes,
    )


def test_목록에_자동_점검_열이_있고_확인_필요만_모아_본다(repo, tmp_path, three_cases):
    mine_pa, mine_ap, other = three_cases
    _add_image(repo, mine_pa, "bad1", ["view_mismatch"])
    _add_image(repo, mine_pa, "bad2", ["no_spacing"])
    _add_image(repo, mine_ap, "fine", [])
    at = open_menu(login_as(repo, tmp_path, "admin"), "케이스 목록")
    table = at.dataframe[0].value
    marks = dict(zip(table["케이스 ID"], table["자동 점검"]))
    assert marks[mine_pa.case_id] == "확인 필요 2" and marks[mine_ap.case_id] == "" and marks[other.case_id] == ""
    at.toggle(key="case_only_flagged").set_value(True).run()
    assert table_ids(at) == {mine_pa.case_id}


def test_관리자는_점검_전_영상을_목록에서_점검한다(repo, tmp_path, three_cases):
    import io

    import numpy as np

    from app.services.storage import FileStorage
    from tests.conftest import build_dataset

    mine_pa = three_cases[0]
    buf = io.BytesIO()
    build_dataset(np.zeros((64, 48), dtype=np.uint16), ViewPosition="AP").save_as(buf, enforce_file_format=True)
    saved = FileStorage(tmp_path / "uploads").save(f"{mine_pa.case_id}/old/original.dcm", buf.getvalue())
    repo.add_image(
        case_id=mine_pa.case_id, rel_path=saved.rel_path, fmt="dicom", size_bytes=saved.size_bytes,
        sha256=saved.sha256, uploader_uid="a", image_id="old",
    )
    at = open_menu(login_as(repo, tmp_path, "admin"), "케이스 목록")
    main_buttons(at, "목록의 케이스 점검하기")[0].click().run()
    assert not at.exception
    assert any("영상 1장을 점검했습니다(확인 필요 1장)" in s.value for s in at.success)
    assert repo.get_image("old").check_codes == ("view_mismatch",)
    table = at.dataframe[0].value
    assert dict(zip(table["케이스 ID"], table["자동 점검"]))[mine_pa.case_id] == "확인 필요 1"


@pytest.mark.parametrize("role", ["reviewer", "uploader"])
def test_관리자가_아니면_점검_전_영상_점검이_보이지_않는다(repo, tmp_path, three_cases, role):
    at = open_menu(login_as(repo, tmp_path, role), "케이스 목록")
    assert not main_buttons(at, "목록의 케이스 점검하기")
    assert not [e for e in at.expander if "점검 전 영상" in e.label]


def test_업로드_결과에_점검_문제와_먼저_올린_케이스를_보여준다():
    def script():
        from app.core.dicom import DicomMeta
        from app.pages.register import _show_upload_result
        from app.services.images import UploadResult
        from app.services.repo import ImageRecord
        from datetime import datetime, timezone

        meta = DicomMeta(
            rows=64, columns=48, photometric_interpretation="MONOCHROME2", bits_stored=12, rescale_slope=1.0,
            rescale_intercept=0.0, window_center=None, window_width=None, pixel_spacing=(0.14, 0.14),
            modality="CR", body_part="CHEST", view_position="AP",
        )
        now = datetime.now(timezone.utc)
        image = ImageRecord("i2", "case2", "p", "dicom", 1, "a" * 64, "u", now, ("view_mismatch", "duplicate"))
        first = ImageRecord("i1", "case1abcdefgh", "p", "dicom", 1, "a" * 64, "u", now, ())
        _show_upload_result(UploadResult(image=image, meta=meta, duplicates=(first,)), "chest_xray_pa")

    at = AppTest.from_function(script).run()
    assert not at.exception
    (warning,) = at.warning
    assert "검사 구분(PA)과 DICOM 촬영 방향(AP)이 다릅니다" in warning.value
    assert "먼저 올린 케이스: case1abc…" in warning.value


def test_점검을_통과한_업로드는_통과_안내만_보인다():
    def script():
        from app.core.dicom import DicomMeta
        from app.pages.register import _show_upload_result
        from app.services.images import UploadResult
        from app.services.repo import ImageRecord
        from datetime import datetime, timezone

        meta = DicomMeta(
            rows=64, columns=48, photometric_interpretation="MONOCHROME2", bits_stored=12, rescale_slope=1.0,
            rescale_intercept=0.0, window_center=None, window_width=None, pixel_spacing=(0.14, 0.14),
            modality="CR", body_part="CHEST", view_position="PA",
        )
        image = ImageRecord("i1", "c", "p", "dicom", 1, "a" * 64, "u", datetime.now(timezone.utc), ())
        _show_upload_result(UploadResult(image=image, meta=meta), "chest_xray_pa")

    at = AppTest.from_function(script).run()
    assert not at.warning and any("자동 점검 통과" in c.value for c in at.caption)
