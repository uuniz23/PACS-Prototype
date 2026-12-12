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


# ---------------------------------------------------------------- 측정값

from app.core.report import NO_MEASURE_TEXT, ReportMeasurement  # noqa: E402


def _m(kind="distance", value=45.24, unit="mm", width=None, height=None, spacing=(0.14, 0.14)):
    return ReportMeasurement("m1", "1번째 영상", kind, value, unit, width, height, spacing, "rev@x.com", T)


def test_측정값_표에_종류_값_단위가_들어간다():
    area = _m("area", 32.1 * 28.4, "mm2", 32.1, 28.4)
    text = render(ReportData(CASE, measurements=(_m(), area)))
    part = text.split("## 측정값")[1].split("## ")[0]
    assert "| 1번째 영상 | 거리 | 45.2 | mm |" in part
    assert "| 1번째 영상 | 넓이 | 911.6 | mm² | 32.1 × 28.4 mm |" in part
    assert "0.14 × 0.14 mm" in part and "rev@x.com" in part and "2026-12-12 09:30" in part
    assert NO_MEASURE_TEXT not in text


def test_PixelSpacing_없는_측정은_픽셀_단위로_적는다():
    part = render(ReportData(CASE, measurements=(_m(value=50.0, unit="px", spacing=None),))).split("## 측정값")[1]
    assert "| 50.0 | px |" in part and "없음(픽셀 단위)" in part
    area = _m("area", 3000.0, "px2", 60.0, 50.0, None)
    part = render(ReportData(CASE, measurements=(area,))).split("## 측정값")[1]
    assert "| 3,000 | px² | 60 × 50 px |" in part


def test_측정이_없으면_없음으로_표시한다():
    assert NO_MEASURE_TEXT in render(ReportData(CASE))
