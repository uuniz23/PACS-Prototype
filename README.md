# PACS-Prototype

Python · Streamlit · Firebase(Authentication, Cloud Firestore) 기반 교육용 웹 PACS 프로토타입입니다.
(초급프로젝트 PBL Term Project)

> **팀 공통 Python 버전: `3.14`** `python --version`의 앞 두 자리가 같아야 합니다.

## 프로젝트 구조

```
PACS-Prototype/
├── streamlit_app.py          앱 진입점 (streamlit run 대상)
├── app/
│   ├── components/           사이드바, 로그인 세션, 케이스 고르기, 화면 모양(CSS)
│   ├── pages/                화면 (로그인, 케이스, 뷰어, 검토, 이력, 사용자)
│   ├── ai/                   AI 모델 호출 (torch는 이 폴더에서만 사용)
│   ├── services/             로그인, 저장소(Repo), 권한, 케이스·영상(등록 영상 자동 점검), 영상 처리, 측정, AI 추론, 메모·리포트, 검토 상태 변경·이력, 케이스 삭제, 파일 저장
│   └── core/                 순수 계산 함수 (DICOM, windowing, 알고리즘, ROI, 측정, 등록 영상 점검 규칙, AI 판정·지표, 리포트 글, 검토 상태 규칙 등)
├── scripts/                  앱 밖에서 실행하는 도구 (처음 관리자 지정, 박스 확인, 박스 크기 mm 분포, AI 평가·측정)
├── reports/
│   ├── ai_eval/              AI 성능 평가 결과 (점수·지표·임계값 비교·사례, 영상 제외). large/ = 지금 기준을 정한 951장 평가
│   └── measure/              정답 박스 mm 분포 근거 자료 (표·그림·CSV, 영상 제외)
├── tests/                    pytest 테스트
├── .streamlit/
│   ├── config.toml           테마·서버 설정
│   └── secrets.toml.example  키 이름 예시 (값 없음)
├── .github/
│   ├── workflows/ci.yml      PR마다 pytest 자동 실행
│   └── pull_request_template.md
├── requirements.txt          앱 패키지
├── requirements-ai.txt       AI 모델 패키지 (선택 설치, torch)
└── requirements-dev.txt      테스트 패키지 (pytest)
```

폴더 구조, 저장 구조, 상태 전이표, 권한표, 화면 흐름은 `design.md`에 있습니다.

## 주요 기능

| 구분 | 기능 |
|---|---|
| 케이스·영상 | 케이스 등록, DICOM 업로드(서버 디스크 저장, sha256 기록), 검색·필터(ID, 검사 구분, 상태, 담당자, 등록일), 관리자 전용 케이스 삭제(삭제 기록 남김) |
| 뷰어 | 밝기·대비(windowing), 확대·이동, 영상 모서리 정보 표시, 정답 박스 그리기·고치기·삭제·보이기 토글 |
| 영상 처리 | 보기 필터 Median(잡음 줄이기)·CLAHE(선명하게)·Otsu(윤곽 나누기): 한 번 고르면 결과가 영상 창에 보이고 처리 이력에 기록(같은 조건은 기존 결과 재사용), 원본과 나란히 비교 |
| ROI | 영상에서 사각형을 찍으면 원본 픽셀 값의 평균·표준편차·최소·최대·픽셀 수, 처리 이력에 영역과 특징값 기록 |
| AI | 폐렴 의심 분류(사전학습 모델, 기준 고정 0.55 / 0.25), "AI 참고 의견"으로 표시하고 기록 |
| 검토 | 배정 → 검토 시작 → 완료·보완 요청 → 재제출·재열기, 상태 이력, 메모·요약 리포트(새 판으로만 고침) |
| **특화 기능 1: 측정 도구** | DICOM PixelSpacing으로 거리·넓이를 mm로 측정(영상을 두 번 클릭), 리포트에 자동 포함 |
| **특화 기능 2: 등록 영상 자동 점검** | 업로드 때 검사 구분↔촬영 방향 불일치, 촬영 방향 없음, 흉부 아님, X-ray 아님, PixelSpacing 없음, 중복 등록을 찾아 표시(케이스 목록 "확인 필요"·필터, 뷰어 영상 정보) |

특화 기능의 필요성과 설계는 `design.md` 8절에 있습니다.

## 로컬 실행

```bash
git clone https://github.com/uuniz23/PACS-Prototype.git
cd PACS-Prototype

python -m venv .venv
# Windows Git Bash:   source .venv/Scripts/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Windows cmd:        .venv\Scripts\activate.bat
# macOS / Linux:      source .venv/bin/activate

pip install -r requirements.txt -r requirements-dev.txt

streamlit run streamlit_app.py   # http://localhost:8501
pytest                            # 테스트
```

오류가 나도 화면에는 코드 위치(traceback)가 보이지 않도록 `.streamlit/config.toml`에 `showErrorDetails = "none"`을 두었습니다.
자세한 오류는 앱을 실행한 터미널에 찍힙니다. 로컬에서 화면으로 보며 디버깅하려면
`streamlit run streamlit_app.py --client.showErrorDetails=full`로 실행합니다.

줄 맨 앞에 `(.venv)`가 보이는 상태(가상환경이 켜진 상태)에서 실행합니다.
Windows는 가상환경 폴더가 `bin`이 아니라 `Scripts`입니다. 사용하는 터미널(Git Bash, PowerShell, cmd)에 맞는 명령을 고르세요.

### 자주 막히는 곳

| 증상 | 원인 | 해결 |
|---|---|---|
| `streamlit: command not found`, `pytest: command not found` | 가상환경이 켜져 있지 않음 (패키지가 가상환경 밖에 설치됨) | 위 활성화 명령 실행 → `(.venv)` 확인 → `pip install -r requirements.txt -r requirements-dev.txt` 다시 실행 |
| `source: .venv/bin/activate: No such file or directory` (Windows) | Windows는 `bin`이 아니라 `Scripts` | `source .venv/Scripts/activate` |
| PowerShell에서 `Activate.ps1` 실행이 막힘 | 스크립트 실행 정책 | cmd에서 `.venv\Scripts\activate.bat` 사용 |
| `python`을 찾을 수 없음 (Windows) | python 경로 미등록 | `py -3.14 -m venv .venv`처럼 `py` 런처 사용 (버전은 팀 공통 버전) |
| `Port 8501 is already in use` | 이전에 켠 앱이 실행 중 | 이전 터미널에서 `Ctrl + C`, 또는 `streamlit run streamlit_app.py --server.port 8502` |

임시로 PATH 문제만 피하려면 `python -m streamlit run streamlit_app.py`, `python -m pytest`처럼 실행할 수 있습니다. 평소에는 가상환경을 켠 상태로 사용합니다.

## 테스트

```bash
pytest            # 전체 (약 30~60초)
pytest -q         # 결과만 짧게
```

- 마지막 줄 예: `1757 passed, 245 skipped`. **건너뛰는(skipped) 테스트는 정상입니다.**
  - 242개: 진짜 Firestore에 연결하는 저장소 테스트. 평소에는 가짜 저장소로 같은 테스트를 돌리고, 진짜 Firestore 확인은 아래 "Firebase 설정"의 `RUN_FIRESTORE_TESTS=1`로 따로 합니다.
  - 3개: 실제 AI 모델 테스트. AI 패키지(`requirements-ai.txt`)를 설치한 PC에서만 돕니다.
- 테스트는 Firebase·AI 패키지 없이 돕니다. 순수 계산(`app/core`), 서비스 규칙(권한·입력 검사·상태 전이), 화면(Streamlit AppTest)을 나눠 확인합니다.
- CI(GitHub Actions)는 PR마다 같은 `pytest`를 실행합니다.

## 데이터 준비 (영상)

영상 데이터는 **저장소에 올리지 않습니다.** 약관상 재배포가 제한되어 있어서, 팀원마다 직접 받습니다.

1. Kaggle 계정으로 로그인하고 RSNA Pneumonia Detection Challenge 페이지에서 규칙에 동의합니다.
2. Data 탭에서 `stage_2_train_images`(DICOM)와 `stage_2_train_labels.csv`를 받습니다.
3. 프로젝트 폴더에 `data/` 폴더를 만들어 넣습니다. 영상은 전체를 쓰지 말고 일부(100~200장)만 골라 씁니다.
4. `data/`와 `*.dcm`은 `.gitignore`에 들어 있으므로 커밋되지 않습니다. `git status`에 보이면 올리기 전에 알려 주세요.
5. 영상을 넣은 뒤 아래 스크립트로 라벨 파일과 박스 위치를 확인할 수 있습니다. 환자·양성·음성·박스 수를 출력하고,
   양성 영상 몇 장에 박스를 그려 `data/box_check/`에 PNG로 저장합니다.
   ```bash
   python scripts/check_boxes.py --n 5
   ```

## Firebase 설정 (비밀 값)

- 실제 키 값은 이 저장소에 없습니다. 값은 **팀장에게 직접 받아** `.streamlit/secrets.toml`에 저장합니다.
- 필요한 키 이름은 `.streamlit/secrets.toml.example`을 참고합니다.
- `secrets.toml`, 서비스 계정 JSON, 비밀번호는 커밋·Issue·PR·단체방에 올리지 않습니다.
- 평소 `pytest`는 Firebase에 연결하지 않습니다(가짜 저장소 사용). 진짜 Firestore로 저장소 코드를 확인하려면 키가 있는 PC에서
  `RUN_FIRESTORE_TESTS=1`을 켜고 `python -m pytest tests/test_repo_contract.py`를 실행합니다.
  이 테스트는 `test_`로 시작하는 임시 컬렉션에만 쓰고 끝나면 지웁니다. (PowerShell: `$env:RUN_FIRESTORE_TESTS=1`)
## 영상 저장 위치 (업로드)

업로드한 DICOM은 Firebase가 아니라 **서버 디스크**에 저장하고, Firestore `images`에는 저장 루트 기준 상대 경로와
크기, sha256만 저장합니다(`design.md` 4절). 저장 위치와 크기 상한은 `.streamlit/secrets.toml`의 `[storage]`로 정합니다.

```toml
[storage]
root_dir = "data/uploads"   # 로컬 예. data/는 .gitignore 대상이라 커밋되지 않습니다
max_file_mb = 5             # 한 파일 최대 크기(MB). RSNA 파일은 최대 185KB(200장 측정)
max_total_gb = 1            # 저장 루트 전체 용량 상한(GB). 중간 크기(128KB)로 약 8,000장
```

- `[storage]`가 없으면 위 기본값으로 동작합니다.
- 서버에서는 저장소 폴더(`~/PACS-Prototype`) **밖**을 지정합니다. 예: `root_dir = "~/pacs-data/uploads"`
  (저장소 폴더 안에 두면 `git pull`·재배포 때 실수로 지워지거나 섞일 수 있습니다.)
- 파일은 `<case_id>/<image_id>/original.dcm`에 저장되고 덮어쓰지 않습니다. 처리 결과는 같은 폴더의 `results/` 아래에 둡니다.
- `max_file_mb`를 바꾸면 `.streamlit/config.toml`의 `maxUploadSize`(브라우저 업로드 한도, MB)도 같은 값으로 맞춥니다.

## AI 모델 설치 (선택)

폐렴 의심 분류에 공개 사전학습 모델을 씁니다. 직접 학습하지 않습니다.

| 항목 | 내용 |
|---|---|
| 모델 | TorchXRayVision DenseNet121, 가중치 `densenet121-res224-rsna` (RSNA Pneumonia Challenge) |
| 출처·라이선스 | https://github.com/mlmed/torchxrayvision · Apache-2.0 |
| 사용하는 출력 | `Pneumonia` 점수(0~1) → 의심(≥0.55) / 보류 / 정상(<0.25). 기준은 고정값이며 화면에서 바꾸지 않음 |
| 성능 (RSNA 951장) | 양성 451장 중 정상으로 놓친 것 12장(2.7%), 검출률 0.900(보류 포함), 음성 중 의심 0.294, 보류 0.169, 정밀도 0.734 → `reports/ai_eval/large/` (처음 99장 평가는 `reports/ai_eval/`) |
| 임계값 0.55 / 0.25를 둔 이유 | AI는 보조 정보다. 양성을 "정상"으로 놓치는 것을 가장 피하고(정상 기준 0.3→0.25: 16장→12장), 헛경보는 의심 기준으로 줄임(0.5→0.55: 음성 중 의심 41%→29%). 대신 보류가 6%→17%로 늘어 검토자가 본다. 비교 표: `reports/ai_eval/large/threshold_choice.md` |
| 코드 | 모델 호출 `app/ai/classifier.py`, 판정·지표 `app/core/classification.py`, 평가 `scripts/evaluate_ai.py`, 화면 추론·기록 `app/services/ai_inference.py` |

AI 패키지가 없어도 앱의 다른 기능과 테스트는 그대로 동작합니다(실제 모델 테스트만 건너뜀).

```bash
# 가상환경을 켠 상태에서. torch는 반드시 CPU 전용으로 먼저 설치합니다.
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-ai.txt
python -c "from app.ai.classifier import load_model; m = load_model(); print([p for p in m.pathologies if p])"
```

- 가중치는 처음 실행할 때 `~/.torchxrayvision/`에 내려받습니다(저장소 밖이라 커밋되지 않음).
- 서버(JCloud)가 외부에서 가중치를 받지 못하면, 로컬의 `~/.torchxrayvision/models_data/` 파일을 서버의 같은 위치로 옮깁니다.
- 화면: 상세·뷰어의 "AI 추론" 버튼(관리자, 담당 검토자). 결과는 처리 이력(runs)에 종류 "AI 추론"으로 남고, 모델은 서버에서 한 번만 불러옵니다.
- 시간·메모리 측정: `python scripts/measure_ai.py <DICOM 파일> --repeat 5 --users 3` (모델 불러오기, 추론 1회, 동시 사용, 최대 메모리).
- 성능 평가: 로컬 `data/`에 RSNA 영상과 라벨을 둔 뒤 `python scripts/evaluate_ai.py --n 500 --out reports/ai_eval/large`
  (지금 기준을 정한 951장 평가). 처음 99장 평가는 `--n 50` → `reports/ai_eval/`.
  모델 없이 지표만 다시 계산: `python scripts/evaluate_ai.py --rescore reports/ai_eval/scores.csv`
- 한계: RSNA 가중치를 같은 RSNA 데이터로 평가해 실제보다 좋게 나왔을 수 있고, 양성 비율이 실제보다 높습니다(`reports/ai_eval/large/README.md`).

## 역할 지정

역할은 관리자(admin), 검토자(reviewer), 등록자(uploader) 세 가지이며 Firestore `users` 문서에 저장됩니다.
역할이 지정되지 않은 계정은 로그인은 되지만 아무 기능도 쓸 수 없습니다. 권한은 `design.md` 6절을 따릅니다.

1. 계정은 Firebase 콘솔의 Authentication에서 먼저 만듭니다.
2. **처음 관리자 한 명**은 키가 있는 PC에서 스크립트로 지정합니다.
   ```bash
   python scripts/set_role.py --email admin@example.com --role admin
   ```
3. 그 뒤로는 관리자가 앱의 "사용자" 화면에서 이메일과 역할을 골라 지정·변경합니다.
   바꾼 기록(누가, 언제)은 같은 화면에 남고, 바뀐 역할은 그 사용자의 **다음 로그인부터** 반영됩니다.
4. 마지막 관리자의 역할은 바꿀 수 없습니다(관리자가 한 명도 없게 되는 것을 막기 위해).

### 케이스 배정

검토자는 **자기에게 배정된 케이스만** 볼 수 있습니다. 관리자가 앱의 "검토" 화면에서 케이스를 고르고 담당 검토자를 지정합니다.
접수 상태이고 영상이 1장 이상인 케이스만 배정할 수 있습니다(`design.md` 5절 상태 전이표).

## 시연 데이터 준비 (JCloud)

시연은 **JCloud 한 곳에서** 합니다. 케이스 정보(Firestore)는 팀이 함께 쓰지만 영상 파일은 올린 컴퓨터에만 저장되므로,
다른 PC에서 올린 영상은 서버에서 열리지 않습니다("영상 파일을 찾을 수 없습니다").

1. 관리자로 JCloud 앱에 로그인해, 시험용으로 만든 케이스가 있으면 케이스 목록의 "관리자: 케이스 삭제"로 지웁니다(사유를 남김).
2. RSNA 영상 중 시연용 8장을 골라 **한 장에 케이스 하나씩** 등록하고 업로드합니다. 검사 구분은 각 파일의 촬영 방향(PA/AP)에 맞게 고릅니다.
   양성(폐렴 의심 박스 있음)과 음성, AP와 PA를 섞어 고르고, AI가 맞힌 것·보류·놓친 것이 함께 있도록 하면 AI 한계를 보여 주기 좋습니다.
3. 케이스 목록의 "관리자: 점검 전 영상 점검"을 한 번 누릅니다(자동 점검 기능 전에 올린 영상이 있을 때만 필요).
4. 담당 검토자를 배정합니다(위 "케이스 배정").
5. 역할별 테스트 계정(관리자, 검토자, 등록자)을 Firebase Authentication에 만들고 위 "역할 지정"으로 역할을 줍니다.

## 협업 규칙

1. 작업은 담당자가 지정된 **Issue**에서 시작합니다.
2. `main`을 최신으로 받고(`git pull origin main`) Issue별 **새 브랜치**에서 작업합니다. 예: `feat/case-register`, `fix/roi-range-check`
3. PR 전에 로컬 `pytest`를 통과시키고, 앱을 실행해 내 기능을 직접 확인합니다.
4. **Pull Request**를 올립니다. 양식을 채우고 리뷰어를 지정합니다. `main`에는 직접 push하지 않습니다.
5. PR 하단 Checks의 CI(pytest)가 초록색인지 확인하고, 리뷰어 승인 후 병합합니다.

CI(GitHub Actions)는 **pytest만** 실행합니다. 배포와 비밀 값 사용은 하지 않습니다.
(pytest는 branch 작업 시 main에서 작동중이던 기능을 훼손했는지 확인하는 과정입니다.)

## 배포 (JCloud)

서버: JCloud 인스턴스 1대(Ubuntu, micro: vCPU 2 / RAM 2 GiB / 디스크 10 GiB). 서버 접속과 배포 반영은 **팀장만** 합니다. 팀원은 아래 주소에서 확인만 합니다.

- 접속 주소: `http://s.jedutools.io:53128` (서버 내부 포트 8080 → 공인 포트 53128으로 포워딩)
- 앱 위치: 서버의 `~/PACS-Prototype` (가상환경 `.venv`에 `requirements.txt`와 AI 패키지(`requirements-ai.txt`, CPU torch) 설치)
- 메모리가 2 GiB라 AI 모델을 불러올 때를 대비해 스왑 1 GiB를 만들어 두었습니다(`free -h`로 확인).
- 비밀 값: 서버에서 직접 만든 `.streamlit/secrets.toml` 사용 (git에 없으며, 값을 바꾸면 서버에서 직접 수정 후 앱 재시작)

### 앱 실행 (tmux로 상시 실행)

```bash
tmux new -s app                      # 처음 한 번 세션 만들기
cd ~/PACS-Prototype && source .venv/bin/activate
streamlit run streamlit_app.py --server.port 8080 --server.address 0.0.0.0
# Ctrl+B 누르고 손을 뗀 뒤 소문자 d → 세션에서 빠져나와도 앱은 계속 실행
```

- 세션 목록: `tmux ls` / 다시 들어가기: `tmux attach -t app`
- 서버가 재부팅되면 앱이 꺼지므로 위 순서로 다시 실행합니다.

### 배포 반영 (PR 병합 후, 팀장이 서버에서)

```bash
tmux attach -t app                   # Ctrl+C로 앱 중지
git pull origin main
pip install -r requirements.txt      # 패키지가 바뀐 경우만 (예: 클릭 측정 부품 streamlit-image-coordinates 추가 때)
pip install -r requirements-ai.txt   # AI 패키지가 바뀐 경우만 (torch는 README "AI 모델 설치"의 CPU 전용 명령으로)
streamlit run streamlit_app.py --server.port 8080 --server.address 0.0.0.0
# Ctrl+B, d
```

- 서버에서는 `main`만 받고, **서버 코드는 직접 수정하지 않습니다**(수정은 항상 PR).
- 반영 후 팀 채널에 "배포 반영함"을 알립니다.
- 앱이 응답하지 않거나 화면에 "오류가 발생했다"는 안내만 보이면 `tmux attach -t app`으로 들어가 오류 메시지를 확인합니다
  (화면에는 오류 상세를 보이지 않게 설정해 두었습니다, `showErrorDetails = "none"`).

## 알려진 한계

| 한계 | 이유 | 개선 방향 |
|---|---|---|
| 브라우저를 새로고침하면 로그아웃된다 | 로그인 정보를 Streamlit 세션(`session_state`)에 두는데, 새로고침하면 새 세션이 만들어진다 | 만료 시간이 있는 로그인 토큰을 쿠키에 저장해 세션을 이어 간다(보안 검토 필요) |
| 영상 파일은 올린 컴퓨터에만 있다 | Firebase Storage 대신 서버 디스크에 저장한다(유료 문제). Firestore 정보는 팀이 함께 쓴다 | 시연·운영은 JCloud 한 곳에서. 여러 서버가 필요하면 공용 파일 저장소로 옮긴다 |
| AI 성능은 실제보다 좋게 나왔을 수 있다 | RSNA 가중치를 같은 RSNA 데이터로 평가했고, 양성 비율이 실제보다 높다 | 다른 기관 데이터나 `densenet121-res224-all` 가중치로 비교 평가 |
| AI 추론은 한 번에 하나씩 처리한다 | 서버 메모리 2 GiB에서 모델을 여러 번 올리지 않도록 잠금을 둔다 | 사용자가 많으면 추론 서버를 따로 둔다 |
| 박스·측정을 고치면 이전 값은 남지 않는다 | 박스는 덮어쓰고 측정은 지운 뒤 다시 만든다(메모·리포트·상태 이력은 새 판으로 남음) | 실제 PACS(GSPS)처럼 고칠 때마다 새 판을 쌓는다 |

분석 수치와 AI 결과는 학습용 모의 결과이며 실제 진단에 쓰지 않습니다.

## 사용한 AI·수업 코드·외부 자료

### AI 도구

각 PR 설명의 "AI 사용 기록"에 자세한 내용이 있습니다.

| 사용 부분 | 도구 | 직접 수정·검증한 내용 |
|---|---|---|
| 작업 목록·Issue 초안, PR 리뷰, PR 설명 초안 | Claude | 팀장이 내용을 고쳐 Issue·PR로 올리고, 리뷰 항목을 직접 확인한 뒤 반영 여부를 결정 |
| 데이터 접근 계층, 권한, 영상 저장·케이스 관리 코드와 테스트 | Claude, Claude Code | 로컬 `pytest`와 앱 실행으로 확인, Firestore 실제 연결 확인 |
| 뷰어·박스 편집·ROI·영상 처리, 메모·리포트, 측정 도구 코드와 테스트 | Claude Code (작성), Claude (리뷰 수정) | 리뷰에서 나온 문제를 수정 PR(#34, #36)로 반영, CI 통과 확인 |
| 화면 개편(로그인·사이드바·PACS식 뷰어 시안과 코드), 검토 상태 판정 연결, 관리자 케이스 삭제, AI 기준 재평가(951장), 클릭 측정·박스, 보기 필터, 등록 영상 자동 점검, 화면 크기 대응 | Claude (시안·코드·테스트 작성, 실제 PACS 사용 방식 조사) | 팀장이 시안을 보고 방향을 정하고, 로컬·JCloud에서 화면을 직접 확인한 뒤 PR(#40~#46)로 병합. 실제 PACS 동작 조사 결과를 보고 ROI·필터·박스 사용 방식을 결정 |
| AI 분류: 모델 호출·판정·평가 스크립트, 추론 화면·기록 | Claude | 로컬에서 패키지 설치·모델 출력 항목·점수 분포를 직접 확인하고 평가 스크립트를 실행해 결과 검토, JCloud에 설치 |

### 외부 자료·라이브러리

| 자료 | 쓴 곳 | 출처·라이선스 |
|---|---|---|
| RSNA Pneumonia Detection Challenge 데이터 (DICOM, 박스 라벨 CSV) | 영상·정답 박스, AI 평가 | Kaggle RSNA Pneumonia Detection Challenge (대회 이용 규칙에 따름, 저장소에 올리지 않음) |
| TorchXRayVision DenseNet121 (`densenet121-res224-rsna`) | 폐렴 의심 분류 | https://github.com/mlmed/torchxrayvision · Apache-2.0 |
| Streamlit, Firebase Authentication·Cloud Firestore(firebase-admin) | 화면, 로그인, 메타데이터 저장 | 각 공식 문서 |
| pydicom, NumPy, OpenCV | DICOM 읽기, windowing, Median·CLAHE·Otsu, 겹쳐 그리기 | 각 공식 문서 |
| streamlit-image-coordinates | 뷰어에서 영상 클릭 위치 받기(측정·ROI·박스) | https://github.com/blackary/streamlit-image-coordinates · MIT |

### 수업 자료

| 내용 | 쓴 곳 |
|---|---|
| 분류 지표(정확도·정밀도·재현율, 보류 처리) — 12주차 | `app/core/classification.py`, `reports/ai_eval/metrics.md` |
