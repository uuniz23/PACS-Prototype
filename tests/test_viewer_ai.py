"""뷰어의 AI 추론 영역 테스트 (Streamlit AppTest).

모델은 가짜(고정 점수)로 바꾼다. 화면은 st.cache_resource로 모델을 한 번만 불러오므로
테스트마다 캐시를 비워 앞 테스트의 가짜 모델이 남지 않게 한다.
"""

import pytest

from app.ai import classifier
from app.pages import viewer as viewer_page
from app.services.ai_inference import run_ai_inference
from app.services.repo import RUN_KIND_AI
from app.services.storage import FileStorage
from tests.test_case_pages import UID, fake_login, login_as, main_buttons, repo  # noqa: F401
from tests.test_viewer_page import make_case, open_viewer

FAKE_MODEL = object()


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    calls = {"load": 0, "predict": 0}

    def load_model(weights=classifier.WEIGHTS):
        calls["load"] += 1
        return FAKE_MODEL

    def predict_score(model, image):
        calls["predict"] += 1
        return 0.8123

    monkeypatch.setattr(classifier, "load_model", load_model)
    monkeypatch.setattr(classifier, "predict_score", predict_score)
    viewer_page._cached_model.clear()
    yield calls
    viewer_page._cached_model.clear()


def ai_runs(repo, image):
    return [r for r in repo.list_runs(image.image_id) if r.kind == RUN_KIND_AI]


def test_검토자에게는_AI_추론_버튼과_안내_문구가_보인다(repo, tmp_path):
    case, _ = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    assert main_buttons(at, "AI 추론")
    captions = " ".join(c.value for c in at.caption)
    assert "교육용 모의 결과이며 실제 진단이 아닙니다" in captions
    assert "정답" in captions and "추정" in captions  # 박스와 AI 결과를 구분하는 문구
    assert "아직 AI 추론 기록이 없습니다" in captions
    assert not at.exception


def test_등록자에게는_AI_추론_버튼이_없다(repo, tmp_path):
    case, _ = make_case(repo, tmp_path, assignee=None, registrant=UID)
    at = open_viewer(login_as(repo, tmp_path, "uploader"), case.case_id)
    assert not main_buttons(at, "AI 추론")
    assert any("관리자와 담당 검토자만" in c.value for c in at.caption)
    assert not at.exception


def test_버튼을_누르면_점수와_판정이_보이고_기록된다(repo, tmp_path, fake_model):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    main_buttons(at, "AI 추론")[0].click().run()
    assert not at.exception
    assert any("이력에 저장" in s.value for s in at.success)
    assert at.metric[0].value == "0.812"
    assert any("의심" in m.value for m in at.markdown)
    runs = ai_runs(repo, images[0])
    assert len(runs) == 1 and runs[0].features["score"] == 0.8123 and runs[0].actor_uid == UID
    # 다시 누르면 기존 결과를 쓰고 모델을 다시 돌리지 않는다
    main_buttons(at, "AI 추론")[0].click().run()
    assert any("기존 결과" in s.value for s in at.success)
    assert len(ai_runs(repo, images[0])) == 1 and fake_model["predict"] == 1


def test_모델은_한_번만_불러온다(repo, tmp_path, fake_model):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    main_buttons(at, "AI 추론")[0].click().run()
    at.main.selectbox[0].select(images[1].image_id).run()
    main_buttons(at, "AI 추론")[0].click().run()
    assert not at.exception
    assert fake_model["predict"] == 2 and fake_model["load"] == 1


def test_이전_기록이_있으면_버튼을_누르지_않아도_보인다(repo, tmp_path):
    case, images = make_case(repo, tmp_path, assignee=None, registrant=UID)
    run_ai_inference(repo, FileStorage(tmp_path / "uploads"), {"uid": "a", "role": "admin"},
                     image_id=images[0].image_id, load_model=lambda: FAKE_MODEL, score_image=lambda m, d: 0.1)
    at = open_viewer(login_as(repo, tmp_path, "uploader"), case.case_id)
    assert not at.exception
    assert at.metric[0].value == "0.100"
    assert any("정상" in m.value for m in at.markdown)


def test_AI_패키지가_없어도_멈추지_않고_이유를_안내한다(repo, tmp_path, monkeypatch):
    def no_package(weights=classifier.WEIGHTS):
        try:
            raise ImportError("No module named 'torch'")
        except ImportError as cause:
            raise classifier.AIUnavailableError("AI 패키지가 설치되지 않았습니다.") from cause

    monkeypatch.setattr(classifier, "load_model", no_package)
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    main_buttons(at, "AI 추론")[0].click().run()
    assert not at.exception
    assert any("AI 패키지가 설치되지 않았습니다" in e.value for e in at.error)
    assert any("AI 모델 설치" in c.value for c in at.caption)
    assert ai_runs(repo, images[0]) == []


def test_이력_목록에_AI_추론이_종류와_함께_나온다(repo, tmp_path):
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "reviewer"), case.case_id)
    main_buttons(at, "AI 추론")[0].click().run()
    table = at.dataframe[-1].value  # 이력 탭의 표
    assert "AI 추론" in list(table["종류"])
    assert any("0.812" in str(v) and "의심" in str(v) for v in table["AI 결과"])
    assert not at.exception


def test_판정_기준은_고정값이고_사용자가_바꾸는_칸이_없다(repo, tmp_path):
    """AI는 참고 의견이다. 기준(의심 ≥ 0.55, 정상 < 0.25)은 평가로 정한 고정값이라 화면에서 바꾸지 않는다."""
    case, images = make_case(repo, tmp_path)
    at = open_viewer(login_as(repo, tmp_path, "admin"), case.case_id)  # 관리자도 마찬가지
    assert not [n for n in at.number_input if "기준" in n.label]
    assert not [e for e in at.expander if "임계값" in e.label]
    main_buttons(at, "AI 추론")[0].click().run()
    (run,) = ai_runs(repo, images[0])
    assert (run.params["suspect_threshold"], run.params["normal_threshold"]) == (0.55, 0.25)
    assert any("판정 기준: 점수 0.55 이상 의심 · 0.25 미만 정상" in c.value for c in at.caption)
    assert any("AI 참고 의견" in m.value for m in at.markdown)
