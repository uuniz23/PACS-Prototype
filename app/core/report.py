"""요약 리포트 글 만들기 (순수 함수: 값 → 마크다운 문장·표).

리포트에는 케이스 정보, 처리 이력, AI 추론 결과, 검토자 판정과 소견, 작성자·작성 시간,
교육용 문구를 담는다. 저장하는 본문은 이 함수가 만든 문자열이므로, 작성 뒤에 이력이 늘어도
이미 저장한 리포트는 바뀌지 않는다.
streamlit, firebase_admin을 import하지 않는다(design.md 2절).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.case_filter import KST
from app.core.measure import KIND_LABELS as MEASURE_KIND_LABELS
from app.core.measure import UNIT_LABELS, round_distance

DISCLAIMER = "교육용 모의 결과이며 실제 진단이 아닙니다."
NO_AI_TEXT = "AI 추론 기록 없음"
NO_RUN_TEXT = "처리 이력 없음"
NO_MEASURE_TEXT = "측정 기록 없음"

VERDICTS = {
    "": "미정",
    "normal": "정상 소견",
    "suspect": "이상 소견 의심",
    "hold": "판단 보류",
}


@dataclass(frozen=True)
class ReportCase:
    case_id: str
    exam_label: str  # 검사 구분(한국어)
    created_at: datetime  # 등록일
    status_label: str
    assignee: str  # 담당자 이메일(없으면 "미배정")


@dataclass(frozen=True)
class ReportRun:
    run_id: str
    image_label: str  # 어느 영상인가
    algorithm: str
    version: str
    params: dict[str, Any]
    roi: dict[str, Any] | None
    features: dict[str, Any]
    actor: str  # 실행자 이메일
    created_at: datetime


@dataclass(frozen=True)
class ReportAi:
    run_id: str
    image_label: str
    model: str
    score: Any  # 없으면 None
    judgment: str  # 없으면 ""
    thresholds: str  # "의심 0.5 / 정상 0.3" 같은 문자열, 없으면 ""
    created_at: datetime


@dataclass(frozen=True)
class ReportMeasurement:
    """측정 한 건. 값은 측정할 때 저장한 값 그대로다(다시 계산하지 않는다)."""

    measurement_id: str
    image_label: str
    kind: str  # "distance" / "area"
    value: float
    unit: str  # "mm", "mm2", "px", "px2"
    width: float | None  # 넓이의 폭 (단위는 mm 또는 px)
    height: float | None
    pixel_spacing: tuple[float, float] | None
    author: str
    created_at: datetime


@dataclass(frozen=True)
class ReportData:
    case: ReportCase
    runs: Sequence[ReportRun] = field(default_factory=tuple)
    ai: Sequence[ReportAi] = field(default_factory=tuple)
    measurements: Sequence[ReportMeasurement] = field(default_factory=tuple)


def _kst(value: datetime) -> str:
    return value.astimezone(KST).strftime("%Y-%m-%d %H:%M")


def _cell(value: Any) -> str:
    """표 칸에 넣을 문자열. 줄바꿈과 '|'는 표가 깨지므로 바꾼다."""
    text = "-" if value is None or value == "" else str(value)
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _compact(value: Any) -> str:
    if value in (None, {}, []):
        return "-"
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _table(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return lines


def _measure_value(m: ReportMeasurement) -> str:
    """거리는 소수점 1자리, 넓이는 단위 그대로 소수점 1자리(px²는 정수)."""
    if m.kind == "distance":
        return f"{round_distance(m.value):.1f}"
    return f"{m.value:,.1f}" if m.unit == "mm2" else f"{m.value:,.0f}"


def _measure_size(m: ReportMeasurement) -> str:
    if m.width is None or m.height is None:
        return "-"
    unit = "mm" if m.unit == "mm2" else "px"
    digits = 1 if unit == "mm" else 0
    return f"{m.width:.{digits}f} × {m.height:.{digits}f} {unit}"


def render_report(
    data: ReportData,
    *,
    verdict: str,
    opinion: str,
    author: str,
    written_at: datetime,
) -> str:
    """리포트 본문(마크다운). `verdict`는 VERDICTS의 키, `opinion`은 검토자가 직접 쓴 소견."""
    case = data.case
    out = [f"# 요약 리포트 — 케이스 {case.case_id}", "", f"> {DISCLAIMER}", ""]

    out += ["## 케이스 정보", ""]
    out += _table(
        ["케이스 ID", "검사 구분", "등록일", "상태", "담당자"],
        [[case.case_id, case.exam_label, _kst(case.created_at), case.status_label, case.assignee]],
    )

    out += ["", "## 처리 이력", ""]
    if data.runs:
        out += _table(
            ["영상", "알고리즘", "버전", "설정값", "ROI", "특징값", "실행자", "실행 시간"],
            [
                [r.image_label, r.algorithm, r.version, _compact(r.params), _compact(r.roi), _compact(r.features),
                 r.actor, _kst(r.created_at)]
                for r in data.runs
            ],
        )
    else:
        out.append(NO_RUN_TEXT)

    out += ["", "## AI 추론 결과", ""]
    if data.ai:
        out += _table(
            ["영상", "모델", "점수", "판정", "임계값", "기록 시간"],
            [[a.image_label, a.model, a.score, a.judgment, a.thresholds, _kst(a.created_at)] for a in data.ai],
        )
    else:
        out.append(NO_AI_TEXT)

    out += ["", "## 측정값", ""]
    if data.measurements:
        out += _table(
            ["영상", "종류", "값", "단위", "폭 × 높이", "PixelSpacing", "측정자", "측정 시간"],
            [
                [
                    m.image_label,
                    MEASURE_KIND_LABELS.get(m.kind, m.kind),
                    _measure_value(m),
                    UNIT_LABELS.get(m.unit, m.unit),
                    _measure_size(m),
                    "없음(픽셀 단위)" if m.pixel_spacing is None else f"{m.pixel_spacing[0]:g} × {m.pixel_spacing[1]:g} mm",
                    m.author,
                    _kst(m.created_at),
                ]
                for m in data.measurements
            ],
        )
    else:
        out.append(NO_MEASURE_TEXT)

    out += ["", "## 검토자 판정과 소견", "", f"- 판정: {VERDICTS.get(verdict, verdict or VERDICTS[''])}", ""]
    out += [opinion.strip() or "(소견 없음)", ""]

    out += ["## 작성 정보", "", f"- 작성자: {author}", f"- 작성 시간: {_kst(written_at)} (KST)", "", "---", DISCLAIMER]
    return "\n".join(out) + "\n"
