"""scripts/evaluate_ai.py 테스트: 저장된 점수로 지표를 다시 만드는 --rescore (torch·영상 없이)."""

import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_ai  # noqa: E402

ROWS = [("p1", 0.9, 1), ("p2", 0.4, 1), ("p3", 0.1, 1), ("p4", 0.8, 0), ("p5", 0.35, 0), ("p6", 0.05, 0)]


def write_scores(path, rows=ROWS):
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["patient_id", "score", "judgment", "judgment_ko", "target"])
        for pid, score, target in rows:
            w.writerow([pid, f"{score:.4f}", "", "", target])


def test_저장된_점수로_지표와_임계값_비교를_다시_만든다(tmp_path):
    src = tmp_path / "scores.csv"
    write_scores(src)
    out = tmp_path / "out"
    m = evaluate_ai.rescore(src, out, 0.5, 0.3)
    # 양성: 0.9 의심, 0.4 보류, 0.1 정상 / 음성: 0.8 의심, 0.35 보류, 0.05 정상
    assert (m.tp, m.fn, m.hold_positive, m.fp, m.tn, m.hold_negative) == (1, 1, 1, 1, 1, 1)
    text = (out / "metrics.md").read_text(encoding="utf-8")
    for name in ("검출률 (보류 포함)", "특이도 (보류 제외)", "음성 중 의심 비율 (보류 포함)"):
        assert name in text
    with (out / "threshold_sweep.csv").open(encoding="utf-8-sig") as f:
        header = next(csv.reader(f))
    assert {"검출률", "특이도"} <= set(header)
    with (out / "scores.csv").open(encoding="utf-8-sig") as f:
        judged = [r["judgment"] for r in csv.DictReader(f)]
    assert judged == ["suspect", "hold", "normal", "suspect", "hold", "normal"]
    assert (out / "cases.md").exists() and not (out / "README.md").exists()  # README(실행 정보)는 만들지 않는다


def test_임계값을_바꿔_다시_계산할_수_있다(tmp_path):
    src = tmp_path / "scores.csv"
    write_scores(src)
    m = evaluate_ai.rescore(src, tmp_path / "out", 0.85, 0.3)
    assert m.tp == 1 and m.fp == 0 and m.holds == 3


@pytest.mark.parametrize(
    "rows",
    [[], [("p1", "abc", 1)], [("p1", 0.5, 2)]],
)
def test_점수_파일이_잘못되면_거부(tmp_path, rows):
    src = tmp_path / "scores.csv"
    if rows and isinstance(rows[0][1], str):
        src.write_text("patient_id,score,target\np1,abc,1\n", encoding="utf-8")
    else:
        write_scores(src, rows)
    with pytest.raises(ValueError):
        evaluate_ai.rescore(src, tmp_path / "out", 0.5, 0.3)
