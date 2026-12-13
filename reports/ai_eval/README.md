# AI 분류 성능 평가 결과

- 실행 날짜: 2026-12-12 13:52 대한민국 표준시
- 모델: TorchXRayVision DenseNet121, 가중치 `densenet121-res224-rsna`, 사용한 출력 항목 `Pneumonia`
- 출처: TorchXRayVision (https://github.com/mlmed/torchxrayvision, Apache-2.0). 직접 학습하지 않음.
- 임계값: 의심 ≥ 0.5, 정상 < 0.3, 그 사이는 보류
- 영상: 양성 49장, 음성 50장 (영상 폴더 `data/stage_2_train_images`에 있는 환자 중 seed=0 무작위 추출, 양성·음성 각 최대 50장)
- 정답: `data/stage_2_train_labels.csv`의 Target (한 환자의 줄 중 하나라도 1이면 양성)
- 읽기 실패로 뺀 영상: 0장
- 추론 시간: 총 9.2초, 영상 1장 평균 0.09초
- 환경: Python 3.14.5, torch 2.15.0+cpu, torchxrayvision 1.5.7

## 한계

- RSNA 가중치는 RSNA 학습 데이터로 학습됐을 가능성이 크다. 같은 데이터(stage_2_train)로 평가했으므로
  성능이 실제보다 좋게 나왔을 수 있다. 가능하면 `densenet121-res224-all` 가중치 결과와 비교한다.
- 양성·음성을 같은 수로 뽑았으므로 실제 유병률(약 22%)과 다르다. 정밀도는 실제보다 높게 보일 수 있다.
- 소규모 표본(99장)이다. 영상 몇 장의 판정이 바뀌어도 지표가 크게 달라질 수 있다.
- 재현율은 보류를 빼고 계산한다. 보류를 포함한 검출률과 음성 쪽 지표(특이도)를 metrics.md에서 같이 본다.
  (양성 49장 중 의심 43장 = 검출률 0.878, 음성 50장 중 19장(38%)을 의심으로 잡음)
- 교육용 모의 결과이며 실제 진단에 쓰지 않는다.

## 임계값을 정한 이유

- AI 결과는 검토자가 참고하는 보조 정보이고 최종 판정은 검토자가 한다. 그래서 양성을 놓치지 않는 쪽
  (의심 기준을 높이지 않음)을 기본으로 두고, 애매한 점수는 보류로 남겨 검토자가 보게 한다.
- 의심 기준을 올리면 정밀도는 오르지만 보류가 크게 는다(threshold_sweep.csv).
- 이 99장 평가로 처음 기준(0.5 / 0.3)을 정했다. 이후 951장 평가로 0.55 / 0.25로 바꿨다(`large/threshold_choice.md`).
  앱은 기준을 고정값으로 쓰고 화면에서 바꾸지 않는다.

## 같은 결과를 다시 만드는 명령

```bash
python scripts/evaluate_ai.py --n 50
```

metrics.md와 threshold_sweep.csv는 검출률·특이도를 추가하면서 저장된 점수로 다시 만들었다(모델을 다시 돌리지 않음).

```bash
python scripts/evaluate_ai.py --rescore reports/ai_eval/scores.csv
```
