"""AI 분류 성능 평가 스크립트 (로컬 전용, torch 필요).

    python scripts/evaluate_ai.py --n 50
    python scripts/evaluate_ai.py --n 50 --weights densenet121-res224-all --out reports/ai_eval/all

하는 일
1. 라벨 CSV에서 영상 폴더에 실제로 있는 양성(Target=1)·음성(Target=0) 환자를 각각 N명 고른다.
   seed를 고정한 무작위 추출이라 같은 명령은 같은 영상을 고른다.
2. 고른 영상을 모두 추론해 폐렴 의심 점수를 계산하고, 두 임계값으로 의심/정상/보류를 판정한다.
3. --out 폴더(기본 reports/ai_eval/)에 저장한다.
     scores.csv          영상별 환자 ID, 점수, 판정, 정답
     metrics.md          혼동행렬과 지표(정확도·정밀도·재현율·보류 비율)
     threshold_sweep.csv 임계값을 하나씩 바꿨을 때의 지표 변화
     cases.md            잘 맞은 사례와 틀린 사례의 환자 ID (보고서·시연용)
     README.md           어떤 영상을 어떻게 골랐는지, 가중치, 임계값, 실행 날짜, 한계

영상 파일과 가중치 파일은 저장소에 커밋하지 않는다. 결과 파일에는 환자 ID(RSNA의 익명 ID)만 들어간다.

주의: RSNA 가중치는 RSNA 학습 데이터로 학습됐을 가능성이 커서, 같은 데이터로 평가하면 성능이
실제보다 좋게 나온다. README.md의 한계 항목에 적고, 가능하면 --weights densenet121-res224-all과 비교한다.
"""

from __future__ import annotations

import argparse
import csv
import platform
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ai.classifier import AIError, MODEL_NAME, TARGET_LABEL, WEIGHTS, load_model, predict_score  # noqa: E402
from app.core.annotations import AnnotationError, parse_labels  # noqa: E402
from app.core.classification import (  # noqa: E402
    DEFAULT_NORMAL_THRESHOLD,
    DEFAULT_SUSPECT_THRESHOLD,
    HOLD,
    JUDGMENT_LABELS,
    NORMAL,
    SUSPECT,
    ClassificationError,
    check_thresholds,
    evaluate,
    format_metric,
    judge_all,
)
from app.core.dicom import DicomReadError, load_dicom  # noqa: E402

SWEEP_VALUES = [round(v / 10, 1) for v in range(1, 10)]  # 0.1 ~ 0.9


def pick_patients(table, image_dir: Path, n: int, seed: int) -> tuple[list[str], list[str]]:
    """영상 폴더에 있는 환자 중 양성·음성을 각각 최대 n명 고른다."""
    present = sorted(p.stem for p in image_dir.glob("*.dcm"))
    positives = [pid for pid in present if table.target_for(pid) == 1]
    negatives = [pid for pid in present if table.target_for(pid) == 0]
    rng = random.Random(seed)
    return (
        sorted(rng.sample(positives, min(n, len(positives)))),
        sorted(rng.sample(negatives, min(n, len(negatives)))),
    )


def metrics_rows(metrics) -> list[tuple[str, str]]:
    return [
        ("정확도 (보류 포함)", format_metric(metrics.accuracy)),
        ("정밀도", format_metric(metrics.precision)),
        ("재현율 (보류 제외)", format_metric(metrics.recall)),
        ("보류 비율", format_metric(metrics.hold_rate)),
    ]


def write_metrics(path: Path, metrics, suspect: float, normal: float) -> None:
    lines = [
        "# 혼동행렬과 지표",
        "",
        f"임계값: 의심 ≥ {suspect}, 정상 < {normal}, 그 사이는 보류 · 영상 {metrics.total}장",
        "",
        "| | 정답 양성 (Target=1) | 정답 음성 (Target=0) |",
        "|---|---|---|",
        f"| 의심 | {metrics.tp} (TP) | {metrics.fp} (FP) |",
        f"| 정상 | {metrics.fn} (FN) | {metrics.tn} (TN) |",
        f"| 보류 | {metrics.hold_positive} | {metrics.hold_negative} |",
        "",
        "| 지표 | 값 |",
        "|---|---|",
        *(f"| {name} | {value} |" for name, value in metrics_rows(metrics)),
        "",
        "- 정확도 = (TP + TN) / 전체. 보류는 분모에 넣고 맞힌 것으로 세지 않는다(수업자료 12주차).",
        "- 정밀도 = TP / (TP + FP), 재현율 = TP / (TP + FN). 보류는 빼고 계산한다.",
        "- '계산 불가'는 분모가 0인 경우다.",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_sweep(path: Path, scores: list[float], targets: list[int], suspect: float, normal: float) -> None:
    """임계값을 한 번에 하나만 바꿔 지표 변화를 기록한다."""
    rows = []
    for vary, fixed_name in (("의심 기준", "정상 기준"), ("정상 기준", "의심 기준")):
        for value in SWEEP_VALUES:
            s, n = (value, normal) if vary == "의심 기준" else (suspect, value)
            try:
                check_thresholds(s, n)
            except ClassificationError:
                continue  # 정상 기준이 의심 기준보다 큰 조합은 건너뛴다
            m = evaluate(judge_all(scores, s, n), targets)
            rows.append(
                {
                    "바꾼 값": vary,
                    "의심 기준": s,
                    "정상 기준": n,
                    "TP": m.tp,
                    "FP": m.fp,
                    "TN": m.tn,
                    "FN": m.fn,
                    "보류": m.holds,
                    "정확도": format_metric(m.accuracy),
                    "정밀도": format_metric(m.precision),
                    "재현율": format_metric(m.recall),
                    "보류 비율": format_metric(m.hold_rate),
                }
            )
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_cases(path: Path, results: list[dict], k: int = 5) -> None:
    def ids(items: list[dict]) -> list[str]:
        return [f"- `{r['patient_id']}` (점수 {r['score']:.3f})" for r in items[:k]] or ["- 없음"]

    by_score = sorted(results, key=lambda r: r["score"], reverse=True)
    tp = [r for r in by_score if r["target"] == 1 and r["judgment"] == SUSPECT]
    tn = [r for r in reversed(by_score) if r["target"] == 0 and r["judgment"] == NORMAL]
    fn = [r for r in reversed(by_score) if r["target"] == 1 and r["judgment"] == NORMAL]
    fp = [r for r in by_score if r["target"] == 0 and r["judgment"] == SUSPECT]
    hold = [r for r in by_score if r["judgment"] == HOLD]
    sections = [
        ("잘 맞은 사례: 양성을 의심으로 (점수 높은 순)", tp),
        ("잘 맞은 사례: 음성을 정상으로 (점수 낮은 순)", tn),
        ("틀린 사례: 양성을 정상으로 놓침 (점수 낮은 순)", fn),
        ("틀린 사례: 음성을 의심으로 (점수 높은 순)", fp),
        ("보류 사례 (점수 높은 순)", hold),
    ]
    lines = ["# 성공·실패 사례", "", f"각 항목 최대 {k}건. 환자 ID로 data/stage_2_train_images/에서 영상을 찾는다.", ""]
    for title, items in sections:
        lines += [f"## {title} — {len(items)}건", "", *ids(items), ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_readme(path: Path, args, n_pos: int, n_neg: int, failed: list[str], seconds: float, versions: str) -> None:
    lines = [
        "# AI 분류 성능 평가 결과",
        "",
        f"- 실행 날짜: {datetime.now(timezone.utc).astimezone():%Y-%m-%d %H:%M %Z}",
        f"- 모델: {MODEL_NAME}, 가중치 `{args.weights}`, 사용한 출력 항목 `{TARGET_LABEL}`",
        "- 출처: TorchXRayVision (https://github.com/mlmed/torchxrayvision, Apache-2.0). 직접 학습하지 않음.",
        f"- 임계값: 의심 ≥ {args.suspect}, 정상 < {args.normal}, 그 사이는 보류",
        f"- 영상: 양성 {n_pos}장, 음성 {n_neg}장 (영상 폴더 `{args.images}`에 있는 환자 중 seed={args.seed} 무작위 추출, 양성·음성 각 최대 {args.n}장)",
        f"- 정답: `{args.labels}`의 Target (한 환자의 줄 중 하나라도 1이면 양성)",
        f"- 읽기 실패로 뺀 영상: {len(failed)}장" + (f" ({', '.join(failed[:10])})" if failed else ""),
        f"- 추론 시간: 총 {seconds:.1f}초, 영상 1장 평균 {seconds / max(n_pos + n_neg - len(failed), 1):.2f}초",
        f"- 환경: {versions}",
        "",
        "## 한계",
        "",
        "- RSNA 가중치는 RSNA 학습 데이터로 학습됐을 가능성이 크다. 같은 데이터(stage_2_train)로 평가했으므로",
        "  성능이 실제보다 좋게 나왔을 수 있다. 가능하면 `densenet121-res224-all` 가중치 결과와 비교한다.",
        "- 양성·음성을 같은 수로 뽑았으므로 실제 유병률(약 22%)과 다르다. 정밀도는 실제보다 높게 보일 수 있다.",
        "- 교육용 모의 결과이며 실제 진단에 쓰지 않는다.",
        "",
        "## 같은 결과를 다시 만드는 명령",
        "",
        "```bash",
        " ".join(["python scripts/evaluate_ai.py", *sys.argv[1:]]),
        "```",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def library_versions() -> str:
    parts = [f"Python {platform.python_version()}"]
    for name in ("torch", "torchxrayvision"):
        try:
            module = __import__(name)
            parts.append(f"{name} {getattr(module, '__version__', '?')}")
        except ImportError:
            parts.append(f"{name} 없음")
    return ", ".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 분류 성능 평가 (RSNA 정답과 비교)")
    parser.add_argument("--labels", default="data/stage_2_train_labels.csv")
    parser.add_argument("--images", default="data/stage_2_train_images")
    parser.add_argument("--out", default="reports/ai_eval")
    parser.add_argument("--n", type=int, default=50, help="양성·음성 각각 고를 영상 수")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--weights", default=WEIGHTS)
    parser.add_argument("--suspect", type=float, default=DEFAULT_SUSPECT_THRESHOLD, help="이 점수 이상이면 의심")
    parser.add_argument("--normal", type=float, default=DEFAULT_NORMAL_THRESHOLD, help="이 점수 미만이면 정상")
    args = parser.parse_args()

    try:
        check_thresholds(args.suspect, args.normal)
        table = parse_labels(Path(args.labels))
    except (ClassificationError, AnnotationError) as err:
        print(err)
        return 1

    positives, negatives = pick_patients(table, Path(args.images), args.n, args.seed)
    if not positives or not negatives:
        print(f"영상 폴더에 양성 {len(positives)}장, 음성 {len(negatives)}장이 있습니다. 둘 다 1장 이상 필요합니다.")
        return 1
    print(f"양성 {len(positives)}장, 음성 {len(negatives)}장으로 평가합니다. 가중치: {args.weights}")

    try:
        model = load_model(args.weights)
    except AIError as err:
        print(err.message)
        return 1

    results, failed = [], []
    started = time.perf_counter()
    for pid in positives + negatives:
        try:
            score = predict_score(model, load_dicom(Path(args.images) / f"{pid}.dcm"))
        except (DicomReadError, AIError) as err:
            print(f"{pid}: 건너뜀 ({err})")
            failed.append(pid)
            continue
        results.append({"patient_id": pid, "score": score, "target": table.target_for(pid)})
    seconds = time.perf_counter() - started

    scores = [r["score"] for r in results]
    targets = [r["target"] for r in results]
    for r, j in zip(results, judge_all(scores, args.suspect, args.normal)):
        r["judgment"] = j

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "scores.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["patient_id", "score", "judgment", "judgment_ko", "target"])
        for r in results:
            writer.writerow([r["patient_id"], f"{r['score']:.4f}", r["judgment"], JUDGMENT_LABELS[r["judgment"]], r["target"]])

    metrics = evaluate([r["judgment"] for r in results], targets)
    write_metrics(out / "metrics.md", metrics, args.suspect, args.normal)
    write_sweep(out / "threshold_sweep.csv", scores, targets, args.suspect, args.normal)
    write_cases(out / "cases.md", results)
    write_readme(out / "README.md", args, len(positives), len(negatives), failed, seconds, library_versions())

    print(f"영상 {metrics.total}장 · " + " · ".join(f"{k} {v}" for k, v in metrics_rows(metrics)))
    print(f"결과를 {out}/에 저장했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
