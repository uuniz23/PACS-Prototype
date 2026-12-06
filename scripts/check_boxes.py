"""실제 RSNA 파일로 박스 라벨을 눈으로 확인하는 스크립트 (로컬 전용).

    python scripts/check_boxes.py
    python scripts/check_boxes.py --labels data/stage_2_train_labels.csv --images data/stage_2_train_images --n 5

하는 일
1. 라벨 CSV 전체를 읽어 환자 수, 양성·음성 수, 박스 수를 출력한다.
   (Kaggle stage 2 train 기준 예상값: 환자 26,684명, 양성 6,012명, 음성 20,672명, 박스 9,555개)
2. 영상 폴더에 있는 DICOM 중 양성 환자 N명을 골라, 영상 위에 박스를 빨간 사각형으로 그려 PNG로 저장한다.
   박스가 폐 음영 위에 제대로 놓이면 "x, y = 왼쪽 위 모서리" 해석이 맞는 것이다.
3. 영상 크기를 벗어나는 박스가 있으면 알려 준다.
4. 영상 폴더의 DICOM 중 라벨 파일에 없는 환자 수를 알려 준다(정답 없음).

결과 PNG는 data/box_check/에 저장한다. data/는 .gitignore에 있으므로 커밋되지 않는다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from app.core.annotations import AnnotationError, parse_labels, validate_box  # noqa: E402
from app.core.dicom import DicomReadError, load_dicom  # noqa: E402
from app.core.windowing import render  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="RSNA 박스 라벨 확인")
    parser.add_argument("--labels", default="data/stage_2_train_labels.csv")
    parser.add_argument("--images", default="data/stage_2_train_images")
    parser.add_argument("--out", default="data/box_check")
    parser.add_argument("--n", type=int, default=5, help="그려 볼 양성 환자 수")
    args = parser.parse_args()

    try:
        table = parse_labels(Path(args.labels))
    except AnnotationError as err:
        print(f"라벨 파일 오류: {err}")
        return 1

    counts = table.counts()
    print(
        f"환자 {counts['patients']}명 (양성 {counts['positive']}, 음성 {counts['negative']}), "
        f"박스 {counts['boxes']}개"
    )

    image_dir = Path(args.images)
    files = sorted(image_dir.glob("*.dcm"))
    if not files:
        print(f"DICOM이 없습니다: {image_dir}")
        return 1
    unknown = [f.stem for f in files if table.target_for(f.stem) is None]
    print(f"영상 폴더: DICOM {len(files)}개, 라벨 파일에 없는 환자 {len(unknown)}명")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    drawn = 0
    for path in files:
        if drawn >= args.n:
            break
        boxes = table.boxes_for(path.stem)
        if not boxes:
            continue
        try:
            image = load_dicom(path)
        except DicomReadError as err:
            print(f"{path.name}: 읽기 실패 ({err})")
            continue

        height, width = image.pixels.shape  # (행, 열) = (세로, 가로)
        canvas = Image.fromarray(render(image)).convert("RGB")
        draw = ImageDraw.Draw(canvas)
        for box in boxes:
            try:
                validate_box(box, width, height)
            except AnnotationError as err:
                print(f"{path.stem}: {err}")
            draw.rectangle([box.x, box.y, box.right, box.bottom], outline=(255, 0, 0), width=4)
            draw.ellipse([box.x - 6, box.y - 6, box.x + 6, box.y + 6], fill=(255, 255, 0))  # 왼쪽 위 = (x, y)

        target = out_dir / f"{path.stem}.png"
        canvas.save(target)
        print(f"{target}  영상 {width}×{height}, 박스 {len(boxes)}개")
        drawn += 1

    if drawn == 0:
        print("영상 폴더에 양성 환자의 DICOM이 없습니다. 양성 환자 영상을 몇 장 넣고 다시 실행해 주세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
