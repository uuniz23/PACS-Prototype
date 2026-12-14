"""요약 리포트 서비스.

- 모으기: 케이스 정보, 영상 처리 이력(선택 가능), 영상마다 가장 최근 AI 추론 기록, 영상별 측정값(거리·넓이)을 모아 `core.report`로 글을 만든다.
- 저장: 종류 report로 작성 시점의 본문을 그대로 저장한다. 다시 쓰면 새 판(replaces_note_id)이다.
  쓴 영상 처리 run_id와 AI run_id는 meta에 남긴다.
- 권한: 관리자와 그 케이스의 담당 검토자(`status.change`와 같은 규칙). 권한표에 리포트 행이 없어 이렇게 정했다.
- 완료 조건: 종류 report인 글이 하나 이상 있어야 한다(`ensure_report_written`, 완료 처리 서비스가 부른다).
- AI 칸: AI 추론 기록(kind=ai_classification)의 아래 `AI_*` 키를 읽는다. AI 추론 서비스(`ai_inference`)는 이 이름으로 저장한다.
이 파일은 streamlit을 import하지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple

from app.core.notes import NoteThread, build_threads, filter_threads
from app.core.report import (
    VERDICTS,
    ReportAi,
    ReportCase,
    ReportData,
    ReportMeasurement,
    ReportRun,
    render_report,
)
from app.core.classification import DEFAULT_NORMAL_THRESHOLD, DEFAULT_SUSPECT_THRESHOLD
from app.services.cases import exam_label, get_visible_case, status_label
from app.services.notes import MAX_NOTE_CHARS, NoteError
from app.services.permissions import STATUS_CHANGE, require, uid_of
from app.services.repo import (
    NOTE_KIND_REPORT,
    RUN_KIND_AI,
    RUN_KIND_IMAGE,
    CaseRecord,
    InvalidValueError,
    MeasurementRecord,
    NoteRecord,
    Repo,
    RunRecord,
    utcnow,
)

REPORT_REQUIRED_MESSAGE = "리포트를 먼저 작성해 주세요."

# AI 추론 기록에서 리포트가 읽는 키 (ai_inference가 이 상수를 import해서 저장한다)
AI_FEATURE_MODEL = "model"  # features: 모델 이름 (없으면 run.algorithm)
AI_FEATURE_SCORE = "score"  # features: 0~1 점수
AI_FEATURE_JUDGMENT = "judgment"  # features: "suspect" / "normal" / "hold"
AI_PARAM_SUSPECT = "suspect_threshold"  # params: 이 점수 이상이면 의심
AI_PARAM_NORMAL = "normal_threshold"  # params: 이 점수 미만이면 정상
AI_JUDGMENT_LABELS = {"suspect": "폐렴 의심", "normal": "정상", "hold": "판단 보류"}


class ReportSources(NamedTuple):
    """리포트에 넣을 수 있는 기록. 화면은 한 번 모아서 목록과 미리보기에 함께 쓴다."""

    case: CaseRecord
    processing: list[tuple[str, RunRecord]]  # [(영상 이름, 영상 처리 run)] 오래된 순
    ai: list[tuple[str, RunRecord]]  # 영상마다 AI 추론 run 한 건 (pick_report_ai_run)
    measurements: Sequence[tuple[str, MeasurementRecord]] = ()  # (영상 이름, 측정) 영상 순서·만든 순서


@dataclass(frozen=True)
class ReportDraft:
    body: str
    run_ids: tuple[str, ...]  # 리포트에 넣은 영상 처리 run_id
    ai_run_ids: tuple[str, ...]  # 리포트에 넣은 AI 추론 run_id
    measurement_ids: tuple[str, ...] = ()  # 리포트에 넣은 측정 ID


def _email(repo: Repo, cache: dict[str, str], uid: str | None) -> str:
    if not uid:
        return "미배정"
    if uid not in cache:
        user = repo.get_user(uid)
        cache[uid] = user.email if user else uid
    return cache[uid]


def _threshold_text(params: dict[str, Any], features: dict[str, Any]) -> str:
    src = {**features, **params}
    parts = []
    for key, name in ((AI_PARAM_SUSPECT, "의심"), (AI_PARAM_NORMAL, "정상"), ("threshold", "기준")):
        if src.get(key) is not None:
            parts.append(f"{name} {src[key]}")
    return " / ".join(parts)


def _ai_row(run: RunRecord, label: str) -> ReportAi:
    f = run.features
    score = f.get(AI_FEATURE_SCORE)
    judgment = str(f.get(AI_FEATURE_JUDGMENT) or f.get("verdict") or "")
    return ReportAi(
        run_id=run.run_id,
        image_label=label,
        model=str(f.get(AI_FEATURE_MODEL) or f.get("model_name") or run.algorithm),
        score=None if score is None else (round(score, 4) if isinstance(score, float) else score),
        judgment=AI_JUDGMENT_LABELS.get(judgment, judgment),
        thresholds=_threshold_text(run.params, f),
        created_at=run.created_at,
    )


def algorithm_label(algorithm: str) -> str:
    """리포트·화면에 쓸 알고리즘 이름: "Median 필터 (median)". 모르는 이름은 그대로."""
    from app.services.processing import ALGORITHM_LABELS  # processing은 OpenCV를 쓰므로 쓸 때 불러온다

    label = ALGORITHM_LABELS.get(algorithm)
    return f"{label} ({algorithm})" if label else algorithm


def pick_report_ai_run(runs: list[RunRecord]) -> RunRecord | None:
    """영상 한 장의 AI 기록(최신이 먼저) 중 리포트에 넣을 것.

    지금 기본 임계값(DEFAULT_*_THRESHOLD)으로 낸 기록 중 가장 최근 것을 먼저 고른다. 기준을 바꾸기 전에
    다른 임계값으로 낸 기록이 리포트 판정을 바꾸지 않게 하기 위해서다. 기본값 기록이 없으면 가장 최근 기록.
    """
    ai_runs = [r for r in runs if r.kind == RUN_KIND_AI]
    for r in ai_runs:
        if (r.params.get(AI_PARAM_SUSPECT), r.params.get(AI_PARAM_NORMAL)) == (
            DEFAULT_SUSPECT_THRESHOLD,
            DEFAULT_NORMAL_THRESHOLD,
        ):
            return r
    return ai_runs[0] if ai_runs else None


def collect_report_runs(repo: Repo, actor: Any, case_id: str) -> ReportSources:
    """(케이스, 영상 처리 기록 [(영상 이름, run)] 오래된 순, 영상마다 AI 기록 한 건(`pick_report_ai_run`)).

    영상 목록과 영상마다 처리 기록을 읽으므로, 한 화면에서 여러 번 부르지 말고 결과를 넘겨 쓴다.
    """
    case = get_visible_case(repo, actor, case_id)
    require(actor, STATUS_CHANGE, case)
    processing: list[tuple[str, RunRecord]] = []
    ai: list[tuple[str, RunRecord]] = []
    measurements: list[tuple[str, MeasurementRecord]] = []
    for n, image in enumerate(repo.list_images(case.case_id), 1):
        label = f"{n}번째 영상 ({image.image_id[:8]})"
        runs = repo.list_runs(image.image_id)  # 최신이 먼저
        ai_run = pick_report_ai_run(runs)
        if ai_run is not None:
            ai.append((label, ai_run))
        processing += [(label, r) for r in reversed(runs) if r.kind == RUN_KIND_IMAGE]
        measurements += [(label, m) for m in repo.list_measurements(image.image_id)]
    processing.sort(key=lambda pair: pair[1].created_at)
    return ReportSources(case, processing, ai, measurements)


def build_report_draft(
    repo: Repo,
    actor: Any,
    case_id: str,
    *,
    run_ids: Iterable[str] | None = None,
    verdict: str = "",
    opinion: str = "",
    now: datetime | None = None,
    sources: ReportSources | None = None,
) -> ReportDraft:
    """리포트 본문을 만든다(저장하지 않는다. 미리보기와 저장이 같은 함수를 쓴다).

    `run_ids`는 넣을 영상 처리 실행(None이면 전부). 이 케이스의 실행이 아닌 ID는 NoteError.
    `sources`는 이미 모은 `collect_report_runs` 결과(없으면 여기서 모은다). 다시 읽지 않기 위한 것이다.
    """
    if verdict not in VERDICTS:
        raise NoteError(f"알 수 없는 판정입니다: {verdict}")
    if not isinstance(opinion, str) or len(opinion) > MAX_NOTE_CHARS:
        raise NoteError(f"소견은 {MAX_NOTE_CHARS:,}자 이하로 써 주세요.")
    if sources is None:
        sources = collect_report_runs(repo, actor, case_id)
    elif sources.case.case_id != case_id:
        raise NoteError("다른 케이스의 기록으로 리포트를 만들 수 없습니다.")
    else:
        require(actor, STATUS_CHANGE, sources.case)  # 넘겨받은 기록이어도 권한은 다시 본다
    case, processing, ai, measurements = sources
    if run_ids is not None:
        chosen = set(run_ids)
        unknown = chosen - {r.run_id for _, r in processing}
        if unknown:
            raise NoteError("이 케이스의 처리 실행이 아닌 항목이 포함되어 있습니다.")
        processing = [(label, r) for label, r in processing if r.run_id in chosen]

    emails: dict[str, str] = {}
    data = ReportData(
        case=ReportCase(
            case_id=case.case_id,
            exam_label=exam_label(case.exam_type),
            created_at=case.created_at,
            status_label=status_label(case.status),
            assignee=_email(repo, emails, case.assignee_uid),
        ),
        runs=tuple(
            ReportRun(
                run_id=r.run_id, image_label=label, algorithm=algorithm_label(r.algorithm), version=r.version, params=r.params,
                roi=r.roi, features=r.features, actor=_email(repo, emails, r.actor_uid), created_at=r.created_at,
            )
            for label, r in processing
        ),
        ai=tuple(_ai_row(r, label) for label, r in ai),
        measurements=tuple(
            ReportMeasurement(
                measurement_id=m.measurement_id, image_label=label, kind=m.kind, value=m.value, unit=m.unit,
                width=m.width, height=m.height, pixel_spacing=m.pixel_spacing,
                author=_email(repo, emails, m.author_uid), created_at=m.created_at,
            )
            for label, m in measurements
        ),
    )
    body = render_report(
        data,
        verdict=verdict,
        opinion=opinion,
        author=_email(repo, emails, uid_of(actor)),
        written_at=now or utcnow(),
    )
    return ReportDraft(
        body,
        tuple(r.run_id for r in data.runs),
        tuple(a.run_id for a in data.ai),
        tuple(m.measurement_id for m in data.measurements),
    )


def save_report(
    repo: Repo,
    actor: Any,
    case_id: str,
    *,
    run_ids: Iterable[str] | None = None,
    verdict: str = "",
    opinion: str = "",
    now: datetime | None = None,
) -> NoteRecord:
    """리포트를 저장한다. 이미 리포트가 있으면 최신 판을 대신하는 새 판으로 저장한다."""
    draft = build_report_draft(repo, actor, case_id, run_ids=run_ids, verdict=verdict, opinion=opinion, now=now)
    threads = list_report_threads(repo, actor, case_id)
    replaces = threads[-1].latest.note_id if threads else None
    try:
        return repo.add_note(
            case_id=case_id,
            body=draft.body,
            author_uid=uid_of(actor),
            kind=NOTE_KIND_REPORT,
            replaces_note_id=replaces,
            meta={
                "run_ids": list(draft.run_ids),
                "ai_run_ids": list(draft.ai_run_ids),
                "measurement_ids": list(draft.measurement_ids),
                "verdict": verdict,
            },
        )
    except InvalidValueError as exc:
        raise NoteError("리포트를 저장할 수 없습니다.") from exc


def list_report_threads(repo: Repo, actor: Any, case_id: str) -> list[NoteThread]:
    case = get_visible_case(repo, actor, case_id)
    return filter_threads(build_threads(repo.list_notes(case.case_id)), (NOTE_KIND_REPORT,))


def latest_report(repo: Repo, actor: Any, case_id: str) -> NoteThread | None:
    """가장 최근 리포트의 판 묶음(최신 판과 이전 판). 없으면 None."""
    threads = list_report_threads(repo, actor, case_id)
    return threads[-1] if threads else None


def has_report(repo: Repo, case_id: str) -> bool:
    """그 케이스에 종류 report인 글이 하나 이상 있는가(완료 조건 "리포트 작성됨")."""
    return any(n.kind == NOTE_KIND_REPORT for n in repo.list_notes(case_id))


def latest_report_verdict(repo: Repo, case_id: str) -> str | None:
    """가장 최근 리포트의 최신 판에 저장된 판정(meta["verdict"]). 리포트가 없으면 None, 판정이 없으면 "".

    완료 처리 서비스가 케이스 판정으로 쓴다(권한 검사는 부르는 쪽이 한다).
    """
    threads = filter_threads(build_threads(repo.list_notes(case_id)), (NOTE_KIND_REPORT,))
    if not threads:
        return None
    return str(threads[-1].latest.meta.get("verdict") or "")


def ensure_report_written(repo: Repo, case_id: str) -> None:
    """완료 처리 서비스가 부른다. 리포트가 없으면 NoteError("리포트를 먼저 작성해 주세요.")."""
    if not has_report(repo, case_id):
        raise NoteError(REPORT_REQUIRED_MESSAGE)
