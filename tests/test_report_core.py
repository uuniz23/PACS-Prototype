"""리포트 글 만들기(app/core/report.py) 테스트."""

from datetime import datetime, timezone

from app.core.report import (
    DISCLAIMER,
    NO_AI_TEXT,
    NO_RUN_TEXT,
    ReportAi,
    ReportCase,
    ReportData,
    ReportRun,
    render_report,
)

T = datetime(2026, 12, 12, 0, 30, tzinfo=timezone.utc)  # KST 09:30
CASE = ReportCase("c1", "흉부 X-ray (PA)", T, "검토 중", "rev@x.com")


def render(data, **kw):
    args = dict(verdict="suspect", opinion="우하엽 음영", author="rev@x.com", written_at=T)
    args.update(kw)
    return render_report(data, **args)


def test_처리_이력과_AI_결과와_판정이_모두_들어간다():
    run = ReportRun("r1", "1번째 영상", "median", "1.0", {"ksize": 3}, {"x": 1}, {"mean": 5.5}, "rev@x.com", T)
    ai = ReportAi("a1", "1번째 영상", "pneu-net", 0.8123, "suspect", "의심 0.5 / 정상 0.3", T)
    text = render(ReportData(CASE, (run,), (ai,)))
    for want in ["c1", "흉부 X-ray (PA)", "2026-12-12 09:30", "검토 중", "median", "1.0", '"ksize": 3',
                 '"mean": 5.5', "pneu-net", "0.8123", "의심 0.5 / 정상 0.3", "이상 소견 의심", "우하엽 음영",
                 "rev@x.com", DISCLAIMER]:
        assert want in text, want
    assert NO_AI_TEXT not in text and NO_RUN_TEXT not in text


def test_기록이_없으면_없음으로_표시한다():
    text = render(ReportData(CASE), verdict="", opinion="  ")
    assert NO_AI_TEXT in text and NO_RUN_TEXT in text
    assert "미정" in text and "(소견 없음)" in text


def test_표를_깨는_문자는_바꾼다():
    run = ReportRun("r1", "a|b", "x\ny", "1", {}, None, {}, "u", T)
    text = render(ReportData(CASE, (run,)))
    assert "a\\|b" in text and "x y" in text


def test_교육용_문구는_위와_아래에_있다():
    text = render(ReportData(CASE))
    assert text.count(DISCLAIMER) == 2
