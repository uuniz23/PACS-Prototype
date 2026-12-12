"""RSNA 양성 영상의 정답 박스 크기를 mm로 바꿔 분포를 저장하는 스크립트 (로컬 전용, 보고서·발표 근거 자료).

    python scripts/measure_boxes.py
    python scripts/measure_boxes.py --labels data/stage_2_train_labels.csv --images data/stage_2_train_images --n 50

하는 일
1. 라벨 CSV에서 양성(Target=1) 환자 중 영상 폴더에 DICOM이 있는 환자를 고른다.
   고르는 방법: 환자 ID 오름차순으로 앞에서부터 N명 (무작위가 아니라서 같은 폴더면 항상 같은 결과).
2. 영상마다 자기 PixelSpacing(DICOM 값)으로 박스의 폭·높이(mm)와 넓이(mm²)를 계산한다.
   PixelSpacing이 없는 영상은 건너뛰고 그 수를 기록한다(고정값으로 대신하지 않는다).
3. reports/measure/ 에 저장한다.
     boxes_mm.csv     박스 한 줄씩 (환자 ID 앞 8자리, 영상 크기, PixelSpacing, 픽셀 크기, mm 크기)
     summary.md       어떤 영상을 어떻게 골랐는지, 분포 표(폭·높이·넓이), 같은 픽셀 크기인데 mm가 다른 예
     boxes_mm.png     그림: (왼쪽) 박스 픽셀 넓이 대 실제 넓이, (오른쪽) 폭·높이(mm) 범위
영상 파일(DICOM)은 저장하지 않는다. data/와 *.dcm은 .gitignore에 있다.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app.core.annotations import AnnotationError, parse_labels, validate_box  # noqa: E402
from app.core.dicom import DicomReadError, load_dicom  # noqa: E402
from app.core.measure import MeasureError, measure_area  # noqa: E402


@dataclass(frozen=True)
class BoxRow:
    patient: str  # 환자 ID 앞 8자리
    columns: int
    rows: int
    row_spacing: float
    col_spacing: float
    x: float
    y: float
    width_px: float
    height_px: float
    width_mm: float
    height_mm: float
    area_mm2: float

    @property
    def area_px(self) -> float:
        return self.width_px * self.height_px


def collect(labels: Path, images: Path, n: int) -> tuple[list[BoxRow], dict]:
    """(박스 행들, 선택 기록). 선택 기록은 summary.md에 그대로 적는다."""
    table = parse_labels(labels)
    files = {p.stem: p for p in sorted(images.glob("*.dcm"))}
    positives = sorted(pid for pid, t in table.targets.items() if t == 1)
    candidates = [pid for pid in positives if pid in files]
    chosen = candidates[:n]
    log = {
        "positive_in_labels": len(positives),
        "positive_with_dicom": len(candidates),
        "requested": n,
        "chosen": len(chosen),
        "skipped_no_spacing": 0,
        "skipped_unreadable": 0,
        "skipped_bad_box": 0,
        "images_used": 0,
    }
    # 참고: 폴더 안 모든 DICOM(음성 포함, 최대 200장)의 PixelSpacing 범위. 영상마다 다르다는 것을 보여 준다.
    scanned = []
    for path in list(files.values())[:200]:
        try:
            sp = load_dicom(path).meta.pixel_spacing
        except DicomReadError:
            continue
        if sp is not None:
            scanned.append(sp[1])
    log["scan_count"] = len(scanned)
    log["scan_min"], log["scan_max"] = (min(scanned), max(scanned)) if scanned else (None, None)
    out: list[BoxRow] = []
    for pid in chosen:
        try:
            meta = load_dicom(files[pid]).meta
        except DicomReadError:
            log["skipped_unreadable"] += 1
            continue
        if meta.pixel_spacing is None:
            log["skipped_no_spacing"] += 1
            continue
        used = False
        for box in table.boxes_for(pid) or ():
            try:
                validate_box(box, meta.columns, meta.rows)
                r = measure_area(box, meta.pixel_spacing, meta.columns, meta.rows)
            except (AnnotationError, MeasureError):
                log["skipped_bad_box"] += 1
                continue
            used = True
            out.append(
                BoxRow(pid[:8], meta.columns, meta.rows, meta.pixel_spacing[0], meta.pixel_spacing[1], box.x, box.y,
                       box.width, box.height, r.width, r.height, r.value)
            )
        log["images_used"] += used
    return out, log


def _stat(values: list[float]) -> list[str]:
    return [f"{f(values):.1f}" for f in (min, statistics.median, statistics.fmean, max)]


def write_csv(rows: list[BoxRow], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["patient8", "columns", "rows", "row_spacing_mm", "col_spacing_mm", "x", "y", "width_px",
                    "height_px", "width_mm", "height_mm", "area_mm2"])
        for r in rows:
            w.writerow([r.patient, r.columns, r.rows, r.row_spacing, r.col_spacing, r.x, r.y, r.width_px,
                        r.height_px, f"{r.width_mm:.2f}", f"{r.height_mm:.2f}", f"{r.area_mm2:.1f}"])


def similar_pixel_pairs(rows: list[BoxRow], tol: float = 0.05) -> list[tuple[BoxRow, BoxRow]]:
    """픽셀 넓이가 tol(5%) 안으로 비슷한데 실제 넓이가 가장 크게 다른 쌍을 최대 3개."""
    pairs = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if abs(a.area_px - b.area_px) <= tol * max(a.area_px, b.area_px) and (a.row_spacing, a.col_spacing) != (
                b.row_spacing, b.col_spacing
            ):
                pairs.append((a, b))
    pairs.sort(key=lambda p: -abs(p[0].area_mm2 - p[1].area_mm2) / max(p[0].area_mm2, p[1].area_mm2))
    return pairs[:3]


def write_summary(rows: list[BoxRow], log: dict, path: Path, labels: Path, images: Path) -> None:
    spacings = sorted({r.row_spacing for r in rows} | {r.col_spacing for r in rows})
    cm2 = [r.area_mm2 / 100 for r in rows]
    lines = [
        "# 정답 박스 크기 (mm) 분포",
        "",
        "RSNA 양성 영상의 정답 박스를 영상마다 자기 PixelSpacing으로 mm로 바꾼 결과입니다. "
        "(`scripts/measure_boxes.py`로 만들었고, 영상 파일은 저장소에 없습니다.)",
        "",
        "## 어떤 영상을 어떻게 골랐나",
        "",
        f"- 라벨 파일: `{labels.name}`, 영상 폴더: `{images.name}` (로컬 경로는 기록하지 않음)",
        f"- 라벨의 양성(Target=1) 환자 {log['positive_in_labels']}명 중 폴더에 DICOM이 있는 환자 {log['positive_with_dicom']}명",
        f"- 선택 방법: 환자 ID 오름차순으로 앞에서 {log['requested']}명 (무작위 아님, 같은 폴더면 같은 결과) → {log['chosen']}명 선택",
        f"- 실제 사용: 영상 {log['images_used']}장, 박스 {len(rows)}개",
        f"- 제외: PixelSpacing 없음 {log['skipped_no_spacing']}장, 읽기 실패 {log['skipped_unreadable']}장, "
        f"영상 밖·잘못된 박스 {log['skipped_bad_box']}개",
        "",
    ]
    if not rows:
        lines += ["사용할 수 있는 박스가 없습니다.", ""]
        path.write_text("\n".join(lines), encoding="utf-8")
        return
    lines += [
        "## PixelSpacing",
        "",
        *(
            [f"- 폴더의 모든 영상(음성 포함) {log['scan_count']}장의 PixelSpacing: {log['scan_min']:.3f} ~ "
             f"{log['scan_max']:.3f} mm (최대/최소 = {log['scan_max'] / log['scan_min']:.2f}배)"]
            if log["scan_count"] else []
        ),
        f"- 박스에 쓴 영상 {log['images_used']}장의 PixelSpacing은 {min(spacings):.3f} ~ {max(spacings):.3f} mm "
        f"(최대/최소 = {max(spacings) / min(spacings):.2f}배). 영상마다 달라서 고정값을 쓰면 안 됩니다.",
        "",
        "## 분포 (박스 단위)",
        "",
        "| 항목 | 최소 | 중앙값 | 평균 | 최대 |",
        "|---|---|---|---|---|",
        "| 폭 (px) | " + " | ".join(_stat([r.width_px for r in rows])) + " |",
        "| 높이 (px) | " + " | ".join(_stat([r.height_px for r in rows])) + " |",
        "| 폭 (mm) | " + " | ".join(_stat([r.width_mm for r in rows])) + " |",
        "| 높이 (mm) | " + " | ".join(_stat([r.height_mm for r in rows])) + " |",
        "| 넓이 (mm²) | " + " | ".join(_stat([r.area_mm2 for r in rows])) + " |",
        "| 넓이 (cm²) | " + " | ".join(_stat(cm2)) + " |",
        "",
        "## 같은 픽셀 크기라도 실제 크기는 다르다",
        "",
    ]
    pairs = similar_pixel_pairs(rows)
    if pairs:
        lines += ["| 박스 A (환자) | 픽셀 넓이 A | 실제 A | 박스 B (환자) | 픽셀 넓이 B | 실제 B | 실제 넓이 차이 |",
                  "|---|---|---|---|---|---|---|"]
        for a, b in pairs:
            diff = abs(a.area_mm2 - b.area_mm2) / max(a.area_mm2, b.area_mm2) * 100
            lines.append(
                f"| {a.patient} | {a.area_px:,.0f} px² | {a.area_mm2 / 100:.1f} cm² (간격 {a.col_spacing:.3f}) "
                f"| {b.patient} | {b.area_px:,.0f} px² | {b.area_mm2 / 100:.1f} cm² (간격 {b.col_spacing:.3f}) | {diff:.1f}% |"
            )
    else:
        lines.append("이번 표본에는 픽셀 넓이가 5% 안으로 비슷하면서 PixelSpacing이 다른 박스 쌍이 없습니다.")
    ratio = [r.area_mm2 / r.area_px for r in rows]
    lines += [
        "",
        f"- 픽셀 1개의 실제 넓이(mm²/px²)는 {min(ratio):.4f} ~ {max(ratio):.4f}로 "
        f"최대 {max(ratio) / min(ratio):.2f}배 차이가 납니다. 같은 픽셀 수의 박스도 영상에 따라 실제 크기가 그만큼 다릅니다.",
        "",
        "박스별 값은 `boxes_mm.csv`, 그림은 `boxes_mm.png`에 있습니다.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def draw_figure(rows: list[BoxRow], path: Path) -> None:
    """(왼쪽) 박스 픽셀 넓이 대 실제 넓이 산점도, (오른쪽) 박스별 폭·높이(mm) 막대. Pillow로 직접 그린다."""
    W, H = 1400, 620
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    big = ImageFont.load_default(size=20)
    font = ImageFont.load_default(size=14)
    ink, grid, blue, orange = (40, 40, 40), (225, 225, 225), (31, 119, 180), (230, 120, 20)

    # ---- 왼쪽: 산점도
    l, t, r, b = 90, 70, 650, 520
    d.text((l, 25), "Box area: pixels vs real size", fill=ink, font=big)
    xs = [x.area_px / 1000 for x in rows]  # 천 px²
    ys = [x.area_mm2 / 100 for x in rows]  # cm²
    xmax, ymax = max(xs) * 1.1, max(ys) * 1.1

    def px(v):
        return l + (r - l) * v / xmax

    def py(v):
        return b - (b - t) * v / ymax

    for k in range(6):
        gx, gy = xmax * k / 5, ymax * k / 5
        d.line([(px(gx), t), (px(gx), b)], fill=grid)
        d.line([(l, py(gy)), (r, py(gy))], fill=grid)
        d.text((px(gx) - 12, b + 8), f"{gx:.0f}", fill=ink, font=font)
        d.text((l - 45, py(gy) - 8), f"{gy:.0f}", fill=ink, font=font)
    d.line([(l, t), (l, b), (r, b)], fill=ink, width=2)
    d.text((l + 170, b + 36), "box area (thousand px2)", fill=ink, font=font)
    d.text((10, t - 28), "real area (cm2)", fill=ink, font=font)
    med = statistics.median(y / x for x, y in zip(xs, ys))
    d.line([(px(0), py(0)), (px(xmax), py(med * xmax))], fill=(160, 160, 160), width=2)
    d.text((px(xmax) - 260, py(med * xmax) + 6), "line: one fixed spacing (median mm2/px2)", fill=(110, 110, 110), font=font)
    for x, y in zip(xs, ys):
        d.ellipse([px(x) - 5, py(y) - 5, px(x) + 5, py(y) + 5], fill=blue, outline="white")

    # ---- 오른쪽: 폭·높이 막대 (mm, 넓이 순)
    ordered = sorted(rows, key=lambda x: x.area_mm2)
    l2, r2 = 800, 1360
    d.text((l2, 25), "Box width / height in mm (per box)", fill=ink, font=big)
    top, bottom = 70, 560
    mmax = max(max(x.width_mm, x.height_mm) for x in ordered) * 1.08
    row_h = (bottom - top) / len(ordered)
    for k in range(6):
        gx = l2 + 70 + (r2 - l2 - 80) * k / 5
        d.line([(gx, top), (gx, bottom)], fill=grid)
        d.text((gx - 12, bottom + 6), f"{mmax * k / 5:.0f}", fill=ink, font=font)
    d.text((l2 + 260, bottom + 32), "mm", fill=ink, font=font)
    scale = (r2 - l2 - 80) / mmax
    for i, x in enumerate(ordered):
        y0 = top + i * row_h
        bh = max(row_h * 0.38, 2)
        d.text((l2 + 62, y0 + row_h / 2 - 8), x.patient, fill=ink, font=font, anchor="ra")
        d.rectangle([l2 + 70, y0 + row_h * 0.1, l2 + 70 + x.width_mm * scale, y0 + row_h * 0.1 + bh], fill=blue)
        d.rectangle([l2 + 70, y0 + row_h * 0.1 + bh, l2 + 70 + x.height_mm * scale, y0 + row_h * 0.1 + 2 * bh], fill=orange)
    d.rectangle([r2 - 150, top - 22, r2 - 136, top - 8], fill=blue)
    d.text((r2 - 130, top - 24), "width", fill=ink, font=font)
    d.rectangle([r2 - 70, top - 22, r2 - 56, top - 8], fill=orange)
    d.text((r2 - 50, top - 24), "height", fill=ink, font=font)
    img.save(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="정답 박스 크기를 mm로 바꿔 분포를 저장")
    parser.add_argument("--labels", default="data/stage_2_train_labels.csv")
    parser.add_argument("--images", default="data/stage_2_train_images")
    parser.add_argument("--out", default="reports/measure")
    parser.add_argument("--n", type=int, default=50, help="사용할 양성 영상 수 (환자 ID 오름차순 앞에서부터)")
    args = parser.parse_args()
    if args.n <= 0:
        print("--n은 1 이상이어야 합니다.")
        return 1

    labels, images, out = Path(args.labels), Path(args.images), Path(args.out)
    try:
        rows, log = collect(labels, images, args.n)
    except AnnotationError as err:
        print(f"라벨 파일 오류: {err}")
        return 1
    if not images.is_dir() or not log["positive_with_dicom"]:
        print(f"라벨에 있는 양성 환자의 DICOM이 영상 폴더에 없습니다: {images}")
        return 1

    out.mkdir(parents=True, exist_ok=True)
    write_csv(rows, out / "boxes_mm.csv")
    write_summary(rows, log, out / "summary.md", labels, images)
    if rows:
        draw_figure(rows, out / "boxes_mm.png")
    print(f"영상 {log['images_used']}장, 박스 {len(rows)}개 → {out}/ (boxes_mm.csv, summary.md, boxes_mm.png)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
