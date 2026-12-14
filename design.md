# 설계 문서

> 상태: **확정 (구현 반영, 2026-12)** — 지금 `main`의 코드와 같은 내용입니다. 바꿀 부분은 PR로 고치고, 바꾼 이유를 PR 설명에 적습니다.
> 대상 데이터: 흉부 X-ray 병변 주석 뷰어 (RSNA Pneumonia Detection, DICOM + 박스 라벨 CSV)

## 1. 범위와 지원 형식

- 지원 형식: **DICOM(.dcm)**. PNG/JPEG는 화면 표시용 변환 결과로만 사용한다.
- 영상 데이터는 저장소에 올리지 않는다(각자 Kaggle에서 받아 `data/`에 둔다, `.gitignore` 처리).
- 서버(JCloud)에 올리는 영상은 시연용 소수만 둔다. (디스크 10 GiB)
- 실제 환자 정보 입력 금지. 테스트 계정 비밀번호는 저장소에 적지 않는다.

## 2. 폴더 구조

```
streamlit_app.py        진입점
app/
  pages/                화면 (입력 받기, 서비스 호출, 결과 보여주기만)
  components/           공통 화면 조각 (사이드바 등)
  core/                 순수 함수: DICOM 읽기, windowing, 알고리즘, ROI, 측정, 뷰어 그리기·좌표 변환, 등록 영상 점검(image_check),
                        상태 전이, 검증, AI 판정·지표, 리포트 글
  ai/                   AI 모델 호출 (torch, torchxrayvision은 여기서만 import)
  services/             Firebase·파일 저장과 기능별 규칙: auth, repo, storage, permissions, cases, images(등록 영상 점검),
                        annotations, processing, measurements, ai_inference, notes, report, review, case_admin, user_admin
tests/                  pytest
```

- 규칙: `app/core/`는 `streamlit`, `firebase_admin`, `torch`를 import하지 않는다. 그래야 `pytest`가 Firebase와 AI 패키지 없이 돈다.
- `app/ai/`는 torch를 함수 안에서 불러온다(lazy import). AI 패키지(`requirements-ai.txt`)는 선택 설치이며 CI는 설치하지 않는다.

## 3. Firestore 컬렉션

Firestore는 표가 아니라 문서 묶음이다. 컬렉션끼리는 ID 값을 필드에 적어 연결한다.

| 컬렉션 | 필드 |
|---|---|
| `users` | uid, email, role(`admin`/`reviewer`/`uploader`), 생성일 |
| `cases` | case_id, 검사 구분, 등록일, 담당자 uid, status, 등록자 uid, 검토자 판정(verdict) |
| `images` | image_id, case_id, 원본 파일 경로, 형식, 크기, sha256, 등록자, 등록 시간, 자동 점검 결과(`check_codes`, `needs_check`) |
| `annotations` | annotation_id, image_id, x, y, width, height, label, 작성자, 작성·수정 시간 |
| `measurements` | measurement_id, image_id, 종류(`distance`/`area`), 원본 픽셀 좌표(두 점 또는 박스), 계산값(폭·높이 포함), 단위(`mm`/`mm2`/`px`/`px2`), 사용한 PixelSpacing, 작성자, 시간 |
| `runs` | run_id, image_id, 종류(kind), 알고리즘, 버전, 파라미터, ROI, 결과 경로, 특징값, 실행자, 실행 시간, run_key |
| `notes` | note_id, case_id, 종류(`memo` 메모 / `report` 요약 리포트 / `resubmit` 재제출 메모), 내용, 작성자, 시간, 이전 판 ID(`replaces_note_id`), 리포트 정보(`meta`: 넣은 처리 실행·판정) |
| `history` | case_id, 이벤트, 이전 상태, 이후 상태, 실행자, 시간, 사유, 판정 |
| `role_history` | change_id, 대상 uid, email, 이전 역할, 바뀐 역할, 바꾼 사람, 시간 |
| `deletions` | deletion_id, 지운 case_id, 검사 구분, 지울 때 상태, 등록자, 사유, 함께 지운 문서·파일 수, 지운 사람, 시간 |

- `runs`의 종류는 영상 처리(`image_processing`)와 AI 추론(`ai_classification`)이다. 영상 처리는 결과 경로가 반드시 있어야 하고, AI 추론은 결과 영상이 없으므로 결과 경로를 비워 둔다(`""`). AI 추론은 알고리즘에 모델 이름, 버전에 가중치 이름, 파라미터에 임계값, 특징값에 점수·판정을 기록한다.
  판정 임계값(의심 ≥ 0.55, 정상 < 0.25)은 성능 평가(RSNA 951장, `reports/ai_eval/large/threshold_choice.md`)로 정한
  고정값이며 화면에서 바꾸지 않는다. AI는 참고 의견이다.
- 한 케이스는 영상 여러 장을 가질 수 있다. 시연 데이터는 영상 1장에 케이스 하나로 등록한다.
- 메모·리포트는 고치거나 지우지 않고 새 판을 추가한다(`replaces_note_id`로 이전 판을 가리킴). 화면은 최신 판을 보여 주고 이전 판도 볼 수 있다.
- **박스 좌표(`annotations`)는 원본 영상의 픽셀 좌표로 저장한다.** 화면의 확대·축소와 무관하게 같은 위치를 가리켜야 한다. (완료 확인: 저장 후 다시 불러와도, 확대·축소 후에도 위치 일치)
- **측정(`measurements`)도 원본 픽셀 좌표로 저장하고, 계산값은 측정 당시의 값을 그대로 둔다.** 계산에는 그 영상의 PixelSpacing을 서버가 읽어 쓰며, 화면은 저장된 좌표로 다시 계산하지 않고 저장값을 보여 준다. PixelSpacing이 없으면 픽셀 단위(`px`, `px2`)로 저장한다. 화면에서는 영상 위를 두 번 클릭해 찍는다(거리: 시작점·끝점, 넓이: 사각형의 두 모서리). 클릭 위치는 확대·보이는 위치·화면 너비를 반영해 원본 픽셀 좌표로 바꾼다(`core.viewer.click_to_original`). 넓이 사각형은 ROI이기도 해서 원본 픽셀 값의 평균·표준편차·최소·최대를 함께 보여 주고, 영상 처리 실행 때 영역으로 넘길 수 있다(실제 PACS의 ROI 도구처럼 측정과 통계를 한 도구로 다룬다).
- `app/core`의 `annotations` 변환 함수(화면 좌표 ↔ 원본 좌표)는 `pytest`로 검증한다.
- 안내문 7쪽 데이터 표(케이스, 영상, 처리 이력, 메모·리포트)의 항목은 위 컬렉션에 모두 들어 있다(대조 완료).

## 4. 영상 파일 저장 규칙

- 원본과 처리 결과를 다른 위치에 두고 **원본은 덮어쓰지 않는다.**
- 경로 예: `uploads/<case_id>/<image_id>/original.dcm`, `uploads/<case_id>/<image_id>/results/<run_key>.png`
- 파일마다 `sha256`을 `images`에 저장하고, 불러올 때 다시 계산해서 다르면 경고한다.
- DB에는 파일 자체가 아니라 **경로 문자열만** 저장한다.
- 저장 위치: JCloud 서버 디스크. (Firebase Storage는 유료 제공이라 사용하지 않는다.)
- 저장 루트는 설정값으로 둔다. 서버 예 `~/pacs-data/uploads`, 로컬 예 `data/uploads`. 서버에서는 저장소 폴더(`~/PACS-Prototype`) 밖에 둔다.
- `images`의 원본 파일 경로에는 저장 루트 기준 상대 경로만 저장한다.

## 5. 검토 상태 전이표

| 현재 상태 | 동작 | 실행 주체 | 다음 상태 | 조건 |
|---|---|---|---|---|
| (없음) | 케이스 등록 | 관리자, 등록자 | 접수 | |
| 접수 | 담당자 배정 | 관리자 | 배정 | 담당자 지정됨, 영상 1장 이상 |
| 배정 | 검토 시작 | 관리자, 담당 검토자 | 검토 중 | |
| 검토 중 | 완료 처리 | 관리자, 담당 검토자 | 완료 | 최신 리포트의 판정이 정상·의심 |
| 검토 중 | 보완 요청 | 관리자, 담당 검토자 | 보완 필요 | 사유 필수 |
| 보완 필요 | 재제출 | 관리자, 해당 케이스 등록자 | 배정 | 보완 내용 메모 필수 |
| 완료 | 재열기 | 관리자 | 검토 중 | 사유 필수 |

- 상태가 바뀔 때마다 `history`에 기록한다.
- 완료할 때 판정을 따로 고르지 않는다. 최신 리포트(최신 판)의 판정(`normal` 정상 소견 / `suspect` 이상 소견 의심)을
  케이스와 history에 함께 저장한다. 리포트가 없거나 판정이 판단 보류(`hold`)·미정이면 완료할 수 없다.
  재열기해도 판정은 지우지 않고 다음 완료 때 그때의 최신 리포트 판정으로 덮어쓴다(이전 판정은 history에 남는다).
- 구현: 전이표와 조건은 `app/core/state_machine.py`, 권한·저장 순서는 `app/services/review.py`.
- 표에 없는 전이는 모두 거부한다.
- 보고서의 상태전이도 그림은 이 표를 기준으로 그린다.

## 6. 역할별 권한표

| 기능 | 동작 이름 | 관리자 | 검토자 | 등록자 |
|---|---|---|---|---|
| 케이스 등록 | `case.create` | 가능 | 불가 | 가능 |
| 목록 조회(케이스 보기) | `case.view` | 가능 | 본인 담당만 가능 | 직접 등록한 것만 가능 |
| 영상 업로드 | `image.upload` | 가능 | 내 담당만 가능 | 본인이 등록한 것만 |
| 처리 실행 | `run.execute` | 가능 | 내 담당만 가능 | 불가능 |
| AI 추론 실행 | `ai.infer` | 가능 | 내 담당만 가능 | 불가능 |
| 박스 추가·수정 | `annotation.edit` | 가능 | 내 담당만 가능 | 불가능 |
| 측정 추가·삭제 | `annotation.edit` | 가능 | 내 담당만 가능 | 불가능 |
| 상태 변경(검토 시작·완료·보완 요청) | `status.change` | 가능 | 내 담당만 가능 | 불가 |
| 상태 변경(재제출) | `status.resubmit` | 가능 | 불가 | 보완 필요인 본인 등록 케이스만 |
| 메모 작성 | `note.write` | 가능 | 내 담당만 가능 | 본인이 등록한 것만 |
| 요약 리포트 작성 | `status.change` | 가능 | 내 담당만 가능 | 불가 |
| 담당 배정 | `case.assign` | 가능 | 불가 | 불가 |
| 재열기 | `case.reopen` | 가능 | 불가 | 불가 |
| 역할 지정 | `user.manage` | 가능 | 불가 | 불가 |
| 케이스 삭제 | `case.delete` | 가능 | 불가 | 불가 |
| 점검 전 영상 다시 점검 | `image.recheck` | 가능 | 불가 | 불가 |

- 케이스 삭제는 관리자만 한다(케이스 목록 화면의 "관리자: 케이스 삭제"). 케이스와 딸린 영상·박스·측정·처리/AI 기록·
  메모·리포트·상태 이력, 서버의 케이스 폴더(영상 파일)를 모두 지우고 되돌릴 수 없다. 케이스 ID를 다시 입력해야 하고,
  사유와 함께 `deletions`에 기록을 남긴다. 상태 이력을 한 줄씩 지우는 기능은 두지 않는다(누가 무엇을 했는지의 기록이므로).
  구현: `app/services/case_admin.py`.
- 측정 추가·삭제는 박스 편집과 같은 권한(`annotation.edit`)이고, 측정 보기는 케이스 보기(`case.view`) 권한이다.
- 요약 리포트는 완료 처리와 같은 사람(관리자, 그 케이스의 담당 검토자)이 쓰므로 `status.change` 권한을 쓴다. 리포트 보기는 `case.view`다.
- 권한 검사는 서비스 계층에서 한다. Admin SDK는 Firestore 보안 규칙을 거치지 않기 때문이다.
- `can(user, action, case)`는 True/False를 돌려주고, 서비스 함수는 시작 부분에서 `require(user, action, case)`를 호출해 불가하면 `PermissionDenied`를 낸다.
- 화면에서 버튼을 숨기는 것은 편의일 뿐이며, 최종 검사는 항상 서비스 함수에서 한다.
- 구현: `app/services/permissions.py`. 케이스 목록의 범위는 `list_scope(user)`로 얻어 `list_cases`에 넘긴다.
- 역할은 로그인할 때 `users` 문서에서 읽어 세션에 둔다. 문서가 없으면 역할 없음이며 모든 동작이 불가하다.
  관리자가 바꾼 역할은 그 사용자의 다음 로그인부터 반영된다. 마지막 관리자의 역할은 바꿀 수 없다.
- 단, 역할 지정은 세션 값을 믿지 않고 실행할 때 저장소에서 역할을 다시 읽어 검사한다(`user_admin.require_fresh`).
  로그인 중에 강등된 관리자가 세션에 남은 값으로 권한을 되찾는 것을 막기 위해서다.
- 이 표는 "누가"만 정한다. 지금 상태에서 그 전이가 허용되는지는 5절 전이표(상태 규칙)가 따로 검사한다.

## 7. 화면 흐름

로그인(좁거나 낮은 화면에서는 소개 영역을 줄이거나 숨기고 폼만 가운데) → 케이스 등록·업로드(등록 영상 자동 점검 결과 표시) → 케이스 목록(검색, 자동 점검 "확인 필요" 표시·필터) → 케이스 상세(뷰어: 도구 막대의 밝기·대비·확대, 영상 클릭 측정·ROI, 보기 필터(고르면 처리 이력에 기록, 파라미터는 세부 설정, 원본과 나란히 비교는 도구 막대 토글), 박스 그리기·다시 그리기·삭제(도구 막대의 박스 모드와 오른쪽 목록, 보이기 토글), AI 추론) → 검토(상태 변경, 메모·리포트) → 이력

## 8. 팀 특화 기능

특화 기능은 두 가지다. 둘 다 "검토자가 판독 근거를 믿고 쓸 수 있게" 하는 쪽을 향한다.

### 8-1. 측정 도구 (Issue #30)
DICOM PixelSpacing으로 거리·넓이를 mm 단위로 잰다. 영상마다 PixelSpacing이 달라 픽셀 크기만으로는 실제 크기를
비교할 수 없다(근거: `reports/measure/summary.md`). 측정은 리포트에 값·단위·PixelSpacing·측정자·시간과 함께 자동으로 들어간다.

### 8-2. 등록 영상 자동 점검
- 업무 불편: 등록 담당자가 검사 구분(PA/AP)을 잘못 고르거나, 흉부가 아닌 영상·PixelSpacing이 없는 파일·이미 올린 파일을
  다시 올려도 검토 단계까지 아무도 모른다. RSNA 데이터는 AP와 PA가 섞여 있고, AP는 심장이 크게 보이는 등 판독에 영향을 준다.
- 기능: 업로드할 때 DICOM 정보로 점검해 결과 코드를 `images.check_codes`에 저장한다. 등록은 막지 않는다.
  점검 항목: 검사 구분 ↔ 촬영 방향(ViewPosition) 불일치, 촬영 방향 없음, 흉부 아님, 일반 X-ray(CR/DX) 아님,
  PixelSpacing 없음, 같은 파일(sha256) 중복 등록. 규칙: `app/core/image_check.py`, 저장·조회: `app/services/images.py`.
- 화면: 업로드 직후 문제와 이유(중복이면 먼저 올린 케이스), 케이스 목록의 "자동 점검" 열과 "확인 필요만" 필터,
  뷰어 영상 정보 카드의 점검 결과. 점검 기능 전에 올린 영상은 관리자가 케이스 목록에서 한 번에 점검한다(`image.recheck`).
- "확인 필요" 케이스는 `needs_check == true` 질의 한 번으로 찾는다(목록을 그릴 때 DICOM 파일을 다시 읽지 않는다).

## 9. 화면 크기와 오류 표시

- 뷰어 영상은 칸 너비에 맞춰 그리고, 클릭 부품의 틀 높이는 영상 비율(aspect-ratio)로 정해 창 크기를 바꿔도 잘리거나
  빈칸이 생기지 않는다. 클릭 좌표는 부품이 보고한 표시 크기로 원본 좌표로 바꾸므로 크기가 바뀌어도 맞다.
- 로그인 화면: 폭 900px 이하에서는 소개 영역이 든 칸을 숨기고 폼(최대 440px)만 가운데 둔다. 높이 860px 이하에서는 소개 영역의 예시 그림을 빼서 한 화면에 들어오게 한다.
- `.streamlit/config.toml`의 `client.showErrorDetails = "none"`: 예상하지 못한 오류가 나도 화면에는 일반 안내만 보이고,
  traceback은 서버 터미널에만 남는다.
