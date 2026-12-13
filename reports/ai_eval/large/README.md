# AI 분류 성능 평가 결과

- 실행 날짜: 2026-12-13 20:49 대한민국 표준시
- 모델: TorchXRayVision DenseNet121, 가중치 `densenet121-res224-rsna`, 사용한 출력 항목 `Pneumonia`
- 출처: TorchXRayVision (https://github.com/mlmed/torchxrayvision, Apache-2.0). 직접 학습하지 않음.
- 임계값: 의심 ≥ 0.55, 정상 < 0.25, 그 사이는 보류
  (처음에는 0.5 / 0.3으로 실행했고, 이 결과로 기준을 정한 뒤 `--rescore --suspect 0.55 --normal 0.25`로 지표를 다시 계산했다)
- 영상: 양성 451장, 음성 500장 (영상 폴더 `data/stage_2_train_images`에 있는 환자 중 seed=0 무작위 추출, 양성·음성 각 최대 500장)
- 정답: `data/stage_2_train_labels.csv`의 Target (한 환자의 줄 중 하나라도 1이면 양성)
- 읽기 실패로 뺀 영상: 0장
- 추론 시간: 총 88.4초, 영상 1장 평균 0.09초
- 전처리: 영상별 최솟값~최댓값으로 밝기를 맞춘 영상 0장 (나머지는 BitsStored 고정 범위)
- 환경: Python 3.14.5, torch 2.15.0+cpu, torchxrayvision 1.5.7

## 한계

- RSNA 가중치는 RSNA 학습 데이터로 학습됐을 가능성이 크다. 같은 데이터(stage_2_train)로 평가했으므로
  성능이 실제보다 좋게 나왔을 수 있다. 가능하면 `densenet121-res224-all` 가중치 결과와 비교한다.
- 양성·음성을 각각 최대 500장씩 뽑았으므로 실제 유병률(약 22%)보다 양성 비율이 높다. 정밀도는 실제보다 높게 보일 수 있다.
- 소규모 표본(951장)이다. 영상 몇 장의 판정이 바뀌어도 지표가 크게 달라질 수 있다.
- 재현율은 보류를 빼고 계산한다. 보류를 포함한 검출률과 음성 쪽 지표(특이도)를 metrics.md에서 같이 본다.
- 교육용 모의 결과이며 실제 진단에 쓰지 않는다.

## 임계값을 정한 이유

- 비교 표와 원칙은 `threshold_choice.md`. 요약: 양성을 "정상"으로 놓치는 것을 가장 피하고(정상 기준 0.25),
  헛경보는 의심 기준(0.55)으로 줄이며, 애매한 점수는 보류로 남겨 검토자가 보게 한다.
- 앱은 이 기준을 고정값으로 쓰고 화면에서 바꾸지 않는다(design.md 2절).

## 같은 결과를 다시 만드는 명령

```bash
python scripts/evaluate_ai.py --n 500 --out reports/ai_eval/large
```
