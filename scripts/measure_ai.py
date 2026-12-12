"""AI 추론 시간·메모리 측정 스크립트 (서버·로컬에서 PR에 적을 숫자를 잴 때, torch 필요).

    python scripts/measure_ai.py data/stage_2_train_images/<환자ID>.dcm
    python scripts/measure_ai.py <DICOM 파일> --repeat 5 --users 3

재는 것
1. 모델 불러오기 시간 (앱을 다시 시작한 뒤 첫 추론에서 걸리는 추가 시간과 같다)
2. 추론 1회 시간 (--repeat번 재서 평균·최대)
3. 여러 명이 동시에 누른 상황 (--users명이 한 번씩). 앱처럼 한 번에 하나씩 처리하므로
   마지막 사람이 기다리는 시간 ≈ 사람 수 × 추론 1회 시간
4. 이 프로세스가 쓴 최대 메모리(RSS). Linux·macOS에서만 나온다.

앱의 기록(runs)은 건드리지 않는다. 영상 파일을 직접 읽어 같은 함수(load_model, predict_score)를 부른다.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ai.classifier import WEIGHTS, AIError, load_model, predict_score  # noqa: E402
from app.core.dicom import DicomReadError, load_dicom  # noqa: E402


def peak_memory_mb() -> float | None:
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 1024 / 1024 if sys.platform == "darwin" else peak / 1024  # macOS는 바이트, Linux는 KB


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 추론 시간·메모리 측정")
    parser.add_argument("dicom", type=Path, help="측정에 쓸 DICOM 파일")
    parser.add_argument("--repeat", type=int, default=5, help="추론 1회 시간을 잴 횟수 (기본 5)")
    parser.add_argument("--users", type=int, default=3, help="동시에 누른 사람 수 (기본 3)")
    args = parser.parse_args()

    try:
        image = load_dicom(args.dicom.read_bytes())
    except (OSError, DicomReadError) as exc:
        print(f"영상을 읽을 수 없습니다: {exc}")
        return 1
    before = peak_memory_mb()

    started = time.perf_counter()
    try:
        model = load_model()
    except AIError as exc:
        print(exc.message)
        return 1
    load_seconds = time.perf_counter() - started

    first_started = time.perf_counter()
    first_score = predict_score(model, image)
    first_seconds = time.perf_counter() - first_started

    times = []
    for _ in range(max(args.repeat, 1)):
        t = time.perf_counter()
        predict_score(model, image)
        times.append(time.perf_counter() - t)

    lock = threading.Lock()  # 앱(app/services/ai_inference.py)과 같이 한 번에 하나씩
    waits: list[float] = []

    def one_user() -> None:
        t = time.perf_counter()
        with lock:
            predict_score(model, image)
        waits.append(time.perf_counter() - t)

    threads = [threading.Thread(target=one_user) for _ in range(max(args.users, 1))]
    t_all = time.perf_counter()
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    all_seconds = time.perf_counter() - t_all
    after = peak_memory_mb()

    print(f"가중치: {WEIGHTS} · 영상: {args.dicom.name} · 점수: {first_score:.4f}")
    print(f"모델 불러오기: {load_seconds:.2f}초")
    print(f"첫 추론(불러온 직후): {first_seconds:.2f}초  → 앱 재시작 후 첫 추론 ≈ {load_seconds + first_seconds:.2f}초")
    print(f"추론 1회: 평균 {statistics.mean(times):.2f}초 · 최대 {max(times):.2f}초 ({len(times)}회)")
    print(f"동시 {len(threads)}명: 전체 {all_seconds:.2f}초 · 가장 오래 기다린 사람 {max(waits):.2f}초")
    if after is not None:
        print(f"최대 메모리(RSS): {after:.0f}MB (모델 불러오기 전 {before:.0f}MB)")
    else:
        print("최대 메모리: 이 OS에서는 잴 수 없습니다. 작업 관리자에서 python 메모리를 확인해 주세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
