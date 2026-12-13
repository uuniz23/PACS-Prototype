"""리포트 서비스 테스트: 모으기, 저장(불변·새 판), 권한, 완료 조건."""

from datetime import datetime, timezone

import pytest

from app.core.report import DISCLAIMER, NO_AI_TEXT
from app.services.notes import NoteError
from app.services.permissions import PermissionDenied
from app.services.report import (
    algorithm_label,
    pick_report_ai_run,
    AI_FEATURE_JUDGMENT,
    AI_FEATURE_MODEL,
    AI_FEATURE_SCORE,
    AI_PARAM_NORMAL,
    AI_PARAM_SUSPECT,
    REPORT_REQUIRED_MESSAGE,
    build_report_draft,
    collect_report_runs,
    ensure_report_written,
    has_report,
    latest_report,
    save_report,
)
from app.services.repo import RUN_KIND_AI, STATUS_ASSIGNED
from tests.fakes.memory_repo import InMemoryRepo

ADMIN = {"uid": "a1", "role": "admin"}
REVIEWER = {"uid": "r1", "role": "reviewer"}
OTHER_REVIEWER = {"uid": "r2", "role": "reviewer"}
UPLOADER = {"uid": "u1", "role": "uploader"}
NOW = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
SHA = "a" * 64


@pytest.fixture
def repo():
    r = InMemoryRepo()
    r.put_user("r1", "rev@x.com", "reviewer")
    r.put_user("a1", "admin@x.com", "admin")
    return r


@pytest.fixture
def case(repo):
    c = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    return repo.change_status(c.case_id, to_status=STATUS_ASSIGNED, actor_uid="a1", event="assign", assignee_uid="r1")


def add_image(repo, case):
    return repo.add_image(case_id=case.case_id, rel_path=f"{case.case_id}/i/original.dcm", fmt="dicom",
                          size_bytes=1, sha256=SHA, uploader_uid="r1")


def add_run(repo, image, algorithm="median", kind="image_processing", features=None, params=None, key=None):
    return repo.add_run(image_id=image.image_id, algorithm=algorithm, version="1.0", params=params or {"ksize": 3},
                        roi=None, result_path="r/x.png", features=features or {"mean": 1.5},
                        run_key=key or f"{algorithm}-{kind}", actor_uid="r1", kind=kind)


def test_기록이_없어도_리포트가_만들어진다(repo, case):
    draft = build_report_draft(repo, REVIEWER, case.case_id, verdict="normal", opinion="이상 없음", now=NOW)
    assert NO_AI_TEXT in draft.body and DISCLAIMER in draft.body
    assert "rev@x.com" in draft.body and "정상 소견" in draft.body and "이상 없음" in draft.body
    assert draft.run_ids == () and draft.ai_run_ids == ()


def test_처리_이력과_AI_결과가_있으면_리포트에_들어간다(repo, case):
    img = add_image(repo, case)
    run = add_run(repo, img, "clahe", params={"clip": 2.0})
    add_run(repo, img, "model-old", kind=RUN_KIND_AI, features={"model": "old", "score": 0.1, "judgment": "normal"}, key="k1")
    ai = add_run(repo, img, "model-new", kind=RUN_KIND_AI, key="k2", params={"suspect_threshold": 0.5, "normal_threshold": 0.3},
                 features={"model": "pneu-net", "score": 0.77, "judgment": "suspect"})
    draft = build_report_draft(repo, REVIEWER, case.case_id, verdict="suspect", now=NOW)
    assert "clahe" in draft.body and '"clip": 2.0' in draft.body
    assert "pneu-net" in draft.body and "0.77" in draft.body and "의심 0.5 / 정상 0.3" in draft.body
    assert "old" not in draft.body.split("## AI 추론 결과")[1].split("##")[0]  # 영상마다 가장 최근 기록만
    assert NO_AI_TEXT not in draft.body
    assert draft.run_ids == (run.run_id,) and draft.ai_run_ids == (ai.run_id,)


def test_넣을_실행을_고를_수_있고_다른_케이스의_실행은_거부(repo, case):
    img = add_image(repo, case)
    keep = add_run(repo, img, "median", key="k1")
    add_run(repo, img, "otsu", key="k2")
    draft = build_report_draft(repo, REVIEWER, case.case_id, run_ids=[keep.run_id], now=NOW)
    assert "median" in draft.body and "otsu" not in draft.body
    other = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    foreign = add_run(repo, add_image(repo, other), "clahe", key="k3")
    with pytest.raises(NoteError):
        build_report_draft(repo, REVIEWER, case.case_id, run_ids=[foreign.run_id], now=NOW)


def test_저장한_리포트는_이력이_늘어도_바뀌지_않고_run_id가_meta에_남는다(repo, case):
    img = add_image(repo, case)
    run = add_run(repo, img, "median", key="k1")
    saved = save_report(repo, REVIEWER, case.case_id, verdict="normal", opinion="소견", now=NOW)
    assert saved.kind == "report" and saved.meta["run_ids"] == [run.run_id] and saved.replaces_note_id is None
    add_run(repo, img, "otsu", key="k2")
    thread = latest_report(repo, REVIEWER, case.case_id)
    assert thread.latest.body == saved.body and "otsu" not in thread.latest.body


def test_다시_쓰면_새_판이고_최신_판과_이전_판이_모두_보인다(repo, case):
    first = save_report(repo, REVIEWER, case.case_id, opinion="v1", now=NOW)
    second = save_report(repo, ADMIN, case.case_id, opinion="v2", now=NOW)
    assert second.replaces_note_id == first.note_id
    thread = latest_report(repo, ADMIN, case.case_id)
    assert "v2" in thread.latest.body and [n.note_id for n in thread.previous] == [first.note_id]


@pytest.mark.parametrize("actor", [OTHER_REVIEWER, UPLOADER])
def test_관리자와_담당_검토자가_아니면_리포트를_쓸_수_없다(repo, case, actor):
    with pytest.raises(PermissionDenied):
        save_report(repo, actor, case.case_id, now=NOW)
    assert not has_report(repo, case.case_id)


def test_알_수_없는_판정과_긴_소견은_거부(repo, case):
    with pytest.raises(NoteError):
        save_report(repo, REVIEWER, case.case_id, verdict="???")
    with pytest.raises(NoteError):
        save_report(repo, REVIEWER, case.case_id, opinion="가" * 2001)
    assert not has_report(repo, case.case_id)


def test_리포트가_없으면_완료_조건에서_거부하고_있으면_통과(repo, case):
    with pytest.raises(NoteError) as exc:
        ensure_report_written(repo, case.case_id)
    assert exc.value.message == REPORT_REQUIRED_MESSAGE
    repo.add_note(case_id=case.case_id, body="메모는 리포트가 아니다", author_uid="r1")
    assert not has_report(repo, case.case_id)
    save_report(repo, REVIEWER, case.case_id, now=NOW)
    ensure_report_written(repo, case.case_id)
    assert has_report(repo, case.case_id)


def test_AI_키_상수로_저장한_기록이_리포트에_한국어_판정으로_나온다(repo, case):
    img = add_image(repo, case)
    add_run(repo, img, "densenet121-res224-rsna", kind=RUN_KIND_AI, key="ai",
            params={AI_PARAM_SUSPECT: 0.5, AI_PARAM_NORMAL: 0.3},
            features={AI_FEATURE_MODEL: "densenet121-res224-rsna", AI_FEATURE_SCORE: 0.81234, AI_FEATURE_JUDGMENT: "suspect"})
    ai_part = build_report_draft(repo, REVIEWER, case.case_id, now=NOW).body.split("## AI 추론 결과")[1].split("##")[0]
    assert "densenet121-res224-rsna" in ai_part and "0.8123" in ai_part and "의심 0.5 / 정상 0.3" in ai_part
    assert "폐렴 의심" in ai_part and "| suspect |" not in ai_part


def test_모아_둔_기록을_넘기면_처리_기록을_다시_읽지_않는다(repo, case):
    img = add_image(repo, case)
    run = add_run(repo, img, "median", key="k1")
    sources = collect_report_runs(repo, REVIEWER, case.case_id)
    calls = []
    original = repo.list_runs
    repo.list_runs = lambda *a, **kw: calls.append(a) or original(*a, **kw)
    draft = build_report_draft(repo, REVIEWER, case.case_id, now=NOW, sources=sources)
    assert calls == [] and draft.run_ids == (run.run_id,)
    assert draft.body == build_report_draft(repo, REVIEWER, case.case_id, now=NOW).body  # 결과는 같다


def test_넘겨받은_기록도_케이스와_권한을_다시_확인한다(repo, case):
    sources = collect_report_runs(repo, REVIEWER, case.case_id)
    other = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    with pytest.raises(NoteError):
        build_report_draft(repo, ADMIN, other.case_id, now=NOW, sources=sources)
    with pytest.raises(PermissionDenied):
        build_report_draft(repo, OTHER_REVIEWER, case.case_id, now=NOW, sources=sources)


# ---------------------------------------------------------------- 측정값


def add_measure(repo, image, value=50.0, author="r1"):
    return repo.add_measurement(
        image_id=image.image_id, kind="distance", coords={"x1": 0, "y1": 0, "x2": 100, "y2": 0}, value=value,
        unit="mm", pixel_spacing=(0.5, 0.5), author_uid=author,
    )


def test_리포트에_그_케이스_영상들의_측정값이_들어간다(repo, case):
    a, b = add_image(repo, case), add_image(repo, case)
    m1 = add_measure(repo, a, 50.0)
    m2 = add_measure(repo, b, 12.34)
    other = repo.create_case(exam_type="chest_xray_pa", registrant_uid="u1")
    add_measure(repo, add_image(repo, other), 99.9)  # 다른 케이스의 측정은 들어가지 않는다
    draft = build_report_draft(repo, REVIEWER, case.case_id, now=NOW)
    part = draft.body.split("## 측정값")[1].split("## ")[0]
    assert "| 거리 | 50.0 | mm |" in part and "| 거리 | 12.3 | mm |" in part and "99.9" not in part
    assert "rev@x.com" in part
    assert set(draft.measurement_ids) == {m1.measurement_id, m2.measurement_id}


def test_측정이_없으면_측정_기록_없음(repo, case):
    add_image(repo, case)
    assert "측정 기록 없음" in build_report_draft(repo, REVIEWER, case.case_id, now=NOW).body


def test_저장한_리포트는_이후_측정이_바뀌어도_그대로다(repo, case):
    img = add_image(repo, case)
    m = add_measure(repo, img, 50.0)
    note = save_report(repo, REVIEWER, case.case_id, now=NOW)
    assert "| 거리 | 50.0 | mm |" in note.body and note.meta["measurement_ids"] == [m.measurement_id]
    repo.delete_measurement(m.measurement_id)
    add_measure(repo, img, 77.7)
    saved = latest_report(repo, REVIEWER, case.case_id).latest
    assert saved.body == note.body and "77.7" not in saved.body and "50.0" in saved.body
    assert "77.7" in build_report_draft(repo, REVIEWER, case.case_id, now=NOW).body  # 새로 쓰면 반영된다


def test_모아_둔_기록을_넘기면_측정도_다시_읽지_않는다(repo, case):
    add_measure(repo, add_image(repo, case))
    sources = collect_report_runs(repo, REVIEWER, case.case_id)
    calls = []
    original = repo.list_measurements
    repo.list_measurements = lambda *a, **kw: calls.append(a) or original(*a, **kw)
    draft = build_report_draft(repo, REVIEWER, case.case_id, now=NOW, sources=sources)
    assert calls == [] and len(draft.measurement_ids) == 1


def test_임계값을_바꿔_시험한_AI_기록보다_기본_임계값_기록을_넣는다(repo, case):
    img = add_image(repo, case)
    default = add_run(repo, img, "m", kind=RUN_KIND_AI, key="d", params={"suspect_threshold": 0.55, "normal_threshold": 0.25},
                      features={"model": "net", "score": 0.077, "judgment": "normal"})
    add_run(repo, img, "m", kind=RUN_KIND_AI, key="t", params={"suspect_threshold": 0.05, "normal_threshold": 0.02},
            features={"model": "net", "score": 0.077, "judgment": "suspect"})  # 나중에 시험한 기록
    draft = build_report_draft(repo, REVIEWER, case.case_id, now=NOW)
    ai_part = draft.body.split("## AI 추론 결과")[1].split("##")[0]
    assert draft.ai_run_ids == (default.run_id,)
    assert "의심 0.55 / 정상 0.25" in ai_part and "폐렴 의심" not in ai_part


def test_기본_임계값_기록이_없으면_가장_최근_AI_기록을_넣는다(repo, case):
    img = add_image(repo, case)
    add_run(repo, img, "m", kind=RUN_KIND_AI, key="a", params={"suspect_threshold": 0.6, "normal_threshold": 0.2})
    latest = add_run(repo, img, "m", kind=RUN_KIND_AI, key="b", params={"suspect_threshold": 0.7, "normal_threshold": 0.2})
    assert pick_report_ai_run(repo.list_runs(img.image_id)).run_id == latest.run_id
    assert pick_report_ai_run([]) is None


def test_처리_알고리즘은_한국어_이름과_함께_나온다(repo, case):
    img = add_image(repo, case)
    add_run(repo, img, "median", key="k1")
    body = build_report_draft(repo, REVIEWER, case.case_id, now=NOW).body
    assert "Median 필터 (median)" in body
    assert algorithm_label("otsu") == "Otsu 임계값 (otsu)" and algorithm_label("unknown") == "unknown"
