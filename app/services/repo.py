"""데이터 접근 계층(Repo)의 약속: 레코드, 예외, 검증, 인터페이스.

서비스 함수와 화면은 Firestore를 직접 만지지 않고 이 파일의 `Repo`만 사용한다.
구현은 둘이다.

    FirestoreRepo   실제 서비스용 (T04 PR 2, app/services/firestore_repo.py)
    InMemoryRepo    pytest 전용 가짜 (tests/fakes/memory_repo.py)

이 파일은 `firebase_admin`, `streamlit`을 import하지 않는다. 그래서 키 없이도
(예: GitHub Actions의 pytest) import할 수 있다.

## Repo가 하는 일 / 하지 않는 일

- 한다: 저장, 조회, ID·시각 생성, 값의 형식 검사, 부모 문서 존재 확인.
- 하지 않는다: 권한 검사(`can`/`require`)와 상태 전이표 검사. 그것은 서비스 계층(T05 등)의 일이다.
  `change_status`도 "표에 있는 전이인가"는 보지 않는다. 다만 상태 값이 알려진 값인지,
  `expected_status`가 맞는지는 본다.

## 공통 규칙 (모든 구현이 같아야 한다. tests/test_repo_contract.py가 확인한다)

- ID(`case_id` 등)는 Repo가 만든다. 호출하는 쪽이 정하지 않는다.
  예외: `add_image`는 `image_id`를 받을 수 있다. 파일 경로(`<case_id>/<image_id>/original.dcm`)를
  정하려면 문서를 저장하기 전에 image_id를 알아야 하기 때문이다. 이미 있는 ID면 `ConflictError`.
- `created_at`/`updated_at`은 Repo가 UTC(시간대 정보 있는 datetime)로 채운다.
- `get_*`는 없으면 `None`을 돌려준다. 수정·삭제처럼 대상이 꼭 있어야 하는 호출과,
  부모가 있어야 하는 `add_*`(없는 case_id에 영상 추가 등)는 `NotFoundError`를 낸다.
- 문서 ID로 쓸 수 없는 값(빈 문자열, `/` 포함 등, `is_valid_id` 참고)은 "존재하지 않는 ID"로 다룬다:
  `get_*`는 `None`, 목록은 빈 목록, 수정·삭제와 부모가 필요한 `add_*`는 `NotFoundError`.
  `put_user`처럼 ID를 새로 만드는 호출만 `InvalidValueError`.
- 돌려받은 레코드를 바꿔도(특히 dict 필드) 저장된 값은 바뀌지 않는다.
- 목록 정렬은 메서드마다 아래에 적었다. 같은 시각이면 먼저 만든 쪽이 앞/뒤에 온다는 것까지는 보장하지 않는다.
- 좌표(`x`,`y`,`width`,`height`)는 **원본 영상의 픽셀 좌표**다(design.md 3절).
- 파일 경로(`rel_path`, `result_path`)는 저장 루트 기준 **상대 경로**만 허용한다(design.md 4절).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

# ---------------------------------------------------------------- 허용 값

# 저장되는 값은 영어, 화면에는 한국어로 보여 준다(화면 쪽에서 변환).
ROLES = ("admin", "reviewer", "uploader")  # 관리자, 검토자, 등록자

# design.md 5절 상태: 접수, 배정, 검토 중, 보완 필요, 완료
STATUS_RECEIVED = "received"
STATUS_ASSIGNED = "assigned"
STATUS_IN_REVIEW = "in_review"
STATUS_NEEDS_REVISION = "needs_revision"
STATUS_COMPLETED = "completed"
STATUSES = (
    STATUS_RECEIVED,
    STATUS_ASSIGNED,
    STATUS_IN_REVIEW,
    STATUS_NEEDS_REVISION,
    STATUS_COMPLETED,
)

# 케이스 판정: 완료할 때 최신 리포트의 판정(meta["verdict"])을 가져와 저장한다(services/review.py).
# 값은 리포트 판정(core/report.py의 VERDICTS)과 같은 문자열이고, 완료할 수 있는 정상·이상 소견 의심만 들어온다.
# (판단 보류 "hold"·미정 ""인 리포트로는 완료할 수 없다.) 화면에는 한국어로 보여 준다(core/state_machine.py).
VERDICT_NORMAL = "normal"
VERDICT_SUSPECT = "suspect"
VERDICTS = (VERDICT_NORMAL, VERDICT_SUSPECT)

# runs의 종류. 영상 처리 기록과 AI 추론 기록(ai_classification)을 같은 목록에서 구분한다.
RUN_KIND_IMAGE = "image_processing"
RUN_KIND_AI = "ai_classification"
RUN_KINDS = (RUN_KIND_IMAGE, RUN_KIND_AI)

# notes의 종류. 메모는 고치지 않고 새 판을 추가한다(replaces_note_id가 이전 판을 가리킨다).
NOTE_KIND_MEMO = "memo"  # 검토 메모
NOTE_KIND_REPORT = "report"  # 요약 리포트
NOTE_KIND_RESUBMIT = "resubmit"  # 재제출 보완 메모
NOTE_KINDS = (NOTE_KIND_MEMO, NOTE_KIND_REPORT, NOTE_KIND_RESUBMIT)

# measurements(거리·넓이 측정)의 종류와 단위. 값 자체는 app/core/measure.py와 같다.
MEASURE_KINDS = ("distance", "area")
MEASURE_UNITS = ("mm", "mm2", "px", "px2")

DEFAULT_LIST_LIMIT = 100  # 무료 요금제의 읽기 한도 때문에 목록은 항상 개수를 제한한다.


# ---------------------------------------------------------------- 예외


class RepoError(Exception):
    """Repo 오류의 공통 부모."""


class NotFoundError(RepoError):
    """대상(또는 부모) 문서가 없다."""


class ConflictError(RepoError):
    """기대한 상태와 실제 상태가 달라 저장하지 않았다(다른 사람이 먼저 바꿈)."""


class InvalidValueError(RepoError, ValueError):
    """값의 형식이 틀렸다(빈 문자열, 알 수 없는 역할·상태, 음수 크기, 위험한 경로 등)."""


# ---------------------------------------------------------------- 레코드
# 읽기 전용(frozen). 바꿀 때는 Repo 메서드를 부른다.


@dataclass(frozen=True)
class UserRecord:
    uid: str
    email: str
    role: str
    created_at: datetime


@dataclass(frozen=True)
class CaseRecord:
    case_id: str
    exam_type: str  # 검사 구분
    status: str
    registrant_uid: str  # 등록자
    assignee_uid: str | None  # 담당자(배정 전에는 None)
    created_at: datetime  # 등록일
    updated_at: datetime
    # 케이스 판정(VERDICTS, 완료할 때 최신 리포트 판정에서 가져옴). 처음 완료하기 전에는 None.
    # 재열기해도 지우지 않고 다음 완료 때 덮어쓴다.
    # 이 필드가 생기기 전에 저장된 케이스는 None으로 읽는다.
    verdict: str | None = None


@dataclass(frozen=True)
class ImageRecord:
    image_id: str
    case_id: str
    rel_path: str  # 저장 루트 기준 상대 경로
    fmt: str  # 형식. 예: "dicom"
    size_bytes: int
    sha256: str
    uploader_uid: str
    created_at: datetime
    # 등록 영상 자동 점검 결과(app/core/image_check의 코드). 빈 튜플 = 점검 통과,
    # None = 점검 기능이 생기기 전에 올린 영상(아직 점검 안 함).
    check_codes: tuple[str, ...] | None = None


@dataclass(frozen=True)
class AnnotationRecord:
    annotation_id: str
    image_id: str
    x: float
    y: float
    width: float
    height: float
    label: str
    author_uid: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class MeasurementRecord:
    """거리·넓이 측정 한 건. 좌표와 계산값은 측정한 당시의 값 그대로다(나중에 다시 계산하지 않는다).

    coords  distance: {"x1","y1","x2","y2"}, area: {"x","y","width","height"} (모두 원본 픽셀 좌표)
    value   계산값(unit 단위). area는 넓이, width·height는 폭·높이(distance는 None)
    pixel_spacing  계산에 쓴 (행 간격, 열 간격) mm. 없었으면 None(픽셀 단위로 계산)
    """

    measurement_id: str
    image_id: str
    kind: str
    coords: dict[str, float]
    value: float
    unit: str
    width: float | None
    height: float | None
    pixel_spacing: tuple[float, float] | None
    author_uid: str
    created_at: datetime


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    image_id: str
    algorithm: str
    version: str
    params: dict[str, Any]
    roi: dict[str, Any] | None
    result_path: str  # 저장 루트 기준 상대 경로. AI 추론 기록은 결과 영상이 없어 ""일 수 있다
    features: dict[str, Any]  # 특징값(평균 등)
    run_key: str  # 같은 영상·알고리즘·파라미터·ROI의 결과를 다시 찾기 위한 키
    actor_uid: str
    created_at: datetime
    kind: str = "image_processing"  # 종류: RUN_KIND_IMAGE(영상 처리) / RUN_KIND_AI(AI 추론)


@dataclass(frozen=True)
class NoteRecord:
    note_id: str
    case_id: str
    body: str
    author_uid: str
    created_at: datetime
    kind: str = "memo"  # 종류: NOTE_KIND_MEMO / NOTE_KIND_REPORT / NOTE_KIND_RESUBMIT
    replaces_note_id: str | None = None  # 이 글이 대신하는 이전 판(처음 쓴 글은 None)
    meta: dict[str, Any] = field(default_factory=dict)  # 리포트에 쓴 기록(run_id 목록 등)


@dataclass(frozen=True)
class HistoryRecord:
    case_id: str
    event: str  # 예: "assign", "start_review"
    from_status: str | None  # 이전 상태(처음 등록이면 None)
    to_status: str
    actor_uid: str
    reason: str | None
    created_at: datetime
    verdict: str | None = None  # 이 변경에서 정한 판정(완료할 때만). 이전 기록은 None으로 읽는다.


# 케이스를 지울 때 함께 지우는 문서 종류(지운 수를 이 이름으로 센다)
DELETION_COUNT_KEYS = ("images", "annotations", "measurements", "runs", "notes", "history")


@dataclass(frozen=True)
class DeletionRecord:
    """케이스 삭제 기록 한 줄(누가 언제 어떤 케이스를 왜 지웠나). 케이스가 사라져도 이 기록은 남는다."""

    deletion_id: str
    case_id: str
    exam_type: str
    status: str  # 지울 때의 상태
    registrant_uid: str
    reason: str
    counts: dict[str, int]  # 함께 지운 문서 수(DELETION_COUNT_KEYS)와 지운 파일 수("files")
    actor_uid: str  # 지운 사람
    created_at: datetime


@dataclass(frozen=True)
class RoleChangeRecord:
    """역할 변경 기록 한 줄(누가 언제 누구의 역할을 무엇에서 무엇으로 바꿨나)."""

    change_id: str
    uid: str  # 역할이 바뀐 사용자
    email: str
    from_role: str | None  # 이전 역할(처음 지정이면 None)
    to_role: str
    actor_uid: str  # 바꾼 사람
    created_at: datetime


# ---------------------------------------------------------------- 도구 함수 (두 구현이 같이 쓴다)


def new_id() -> str:
    """무작위 ID. Firestore 문서 ID로도 쓸 수 있는 영숫자 32자."""
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def is_valid_id(value: object) -> bool:
    """Firestore 문서 ID로 쓸 수 있는 값인가. 쓸 수 없는 ID는 "존재하지 않는 ID"로 다룬다.

    - 빈 문자열, `.`, `..`은 안 된다.
    - `/`가 들어 있으면 안 된다. Firestore는 ID의 `/`를 경로 구분자로 해석해서, `a/b`는 오류가 나고
      `a/b/c`는 하위 컬렉션의 다른 문서를 읽는다. 화면에서 ID를 입력값으로 받을 수 있으므로 막는다.
    - `__x__`처럼 앞뒤가 밑줄 두 개인 값은 Firestore 예약 이름이라 안 된다.
    - 길이는 1500바이트 이하.
    """
    if not isinstance(value, str) or value in ("", ".", ".."):
        return False
    if "/" in value or (value.startswith("__") and value.endswith("__")):
        return False
    return len(value.encode("utf-8")) <= 1500


def require_doc_id(value: object, name: str) -> str:
    """문서 ID로 쓸 수 있는 값이어야 한다(만들거나 저장할 때 사용)."""
    if not is_valid_id(value):
        raise InvalidValueError(f"{name}은(는) 문서 ID로 쓸 수 없는 값입니다(빈 값, '/' 포함 등): {value!r}")
    return value  # type: ignore[return-value]


def require_text(value: object, name: str) -> str:
    """비어 있지 않은 문자열이어야 한다. 앞뒤 공백은 그대로 둔다(없애지 않는다)."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidValueError(f"{name}은(는) 비어 있지 않은 문자열이어야 합니다.")
    return value


# Firestore는 where(==)에 쓰는 값이 너무 길면 질의를 거부한다
# ("value for ... is too large to be used in a query"). 문서에 적힌 색인 값 한도는 1500바이트지만,
# 실제로는 정확히 1500바이트인 값도 거부되었다(진짜 Firestore 테스트로 확인). 정확한 한계를 모르므로
# 넉넉한 값으로 제한한다. 저장은 되는데 찾을 수 없는 값이 생기지 않도록, 질의 조건으로 쓰는 필드
# (registrant_uid, assignee_uid, run_key)는 저장할 때부터 이 길이로 제한한다.
# (Firebase Auth uid는 최대 128자이고 ID는 uuid 32자라 실제 사용에는 영향이 없다.)
MAX_QUERY_BYTES = 1000


def fits_query(value: object) -> bool:
    """질의 조건(where ==)에 쓸 수 있는 길이의 문자열인가."""
    return isinstance(value, str) and len(value.encode("utf-8")) <= MAX_QUERY_BYTES


def require_query_text(value: object, name: str) -> str:
    """비어 있지 않고, 질의 조건으로 쓸 수 있는 길이(1500바이트 이하)여야 한다."""
    text = require_text(value, name)
    if not fits_query(text):
        raise InvalidValueError(f"{name}은(는) {MAX_QUERY_BYTES}바이트 이하여야 합니다.")
    return text


def require_role(role: object) -> str:
    if role not in ROLES:
        raise InvalidValueError(f"role은 {ROLES} 중 하나여야 합니다: {role!r}")
    return role  # type: ignore[return-value]


def require_status(status: object, name: str = "status") -> str:
    if status not in STATUSES:
        raise InvalidValueError(f"{name}는 {STATUSES} 중 하나여야 합니다: {status!r}")
    return status  # type: ignore[return-value]


def require_verdict(verdict: object) -> str:
    if verdict not in VERDICTS:
        raise InvalidValueError(f"verdict는 {VERDICTS} 중 하나여야 합니다: {verdict!r}")
    return verdict  # type: ignore[return-value]


def require_rel_path(path: object, name: str) -> str:
    """저장 루트 기준 상대 경로만 통과시킨다. 절대 경로, `..`, 역슬래시, 드라이브 문자는 거부."""
    text = require_text(path, name)
    if "\\" in text or "\x00" in text:
        raise InvalidValueError(f"{name}에 '\\' 또는 널 문자를 쓸 수 없습니다: {text!r}")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise InvalidValueError(f"{name}은(는) 상대 경로여야 합니다: {text!r}")
    parts = text.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise InvalidValueError(f"{name}에 빈 구간, '.', '..'을 쓸 수 없습니다: {text!r}")
    return text


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.match(value))


def require_check_codes(value: object) -> tuple[str, ...]:
    """점검 코드 목록: 비어 있지 않은 문자열들. 순서를 지키고 중복은 뺀다."""
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise InvalidValueError("check_codes는 문자열 목록이어야 합니다.")
    out: list[str] = []
    for code in value:
        if not isinstance(code, str) or not code.strip():
            raise InvalidValueError("check_codes에는 비어 있지 않은 문자열만 넣을 수 있습니다.")
        if code not in out:
            out.append(code)
    return tuple(out)


def require_sha256(value: object) -> str:
    if not isinstance(value, str) or not _SHA256_RE.match(value):
        raise InvalidValueError("sha256은 소문자 16진수 64자여야 합니다.")
    return value


def require_size(value: object) -> int:
    # bool은 int의 하위 타입이라 따로 거른다.
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidValueError("size_bytes는 0 이상의 정수여야 합니다.")
    return value


def require_box(x: object, y: object, width: object, height: object) -> tuple[float, float, float, float]:
    """박스: x,y는 0 이상, width,height는 0보다 커야 한다. 숫자(NaN/무한대 제외)만 허용."""
    values = []
    for name, v in (("x", x), ("y", y), ("width", width), ("height", height)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
            raise InvalidValueError(f"{name}은(는) 유한한 숫자여야 합니다: {v!r}")
        values.append(float(v))
    bx, by, bw, bh = values
    if bx < 0 or by < 0:
        raise InvalidValueError("x, y는 0 이상이어야 합니다.")
    if bw <= 0 or bh <= 0:
        raise InvalidValueError("width, height는 0보다 커야 합니다.")
    return bx, by, bw, bh


_MEASURE_COORD_KEYS = {
    "distance": ("x1", "y1", "x2", "y2"),
    "area": ("x", "y", "width", "height"),
}


def _finite(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value in (
        float("inf"), float("-inf")
    ):
        raise InvalidValueError(f"{name}은(는) 유한한 숫자여야 합니다: {value!r}")
    return float(value)


def require_measurement(
    kind: object,
    coords: object,
    value: object,
    unit: object,
    width: object,
    height: object,
    pixel_spacing: object,
) -> tuple[str, dict[str, float], float, str, float | None, float | None, tuple[float, float] | None]:
    """측정 값을 검사해 정리한 튜플을 돌려준다(kind, coords, value, unit, width, height, pixel_spacing)."""
    if kind not in MEASURE_KINDS:
        raise InvalidValueError(f"kind는 {MEASURE_KINDS} 중 하나여야 합니다: {kind!r}")
    if unit not in MEASURE_UNITS:
        raise InvalidValueError(f"unit은 {MEASURE_UNITS} 중 하나여야 합니다: {unit!r}")
    # 거리는 mm·px, 넓이는 mm2·px2만 짝이 맞는다.
    if (kind == "distance") != (unit in ("mm", "px")):
        raise InvalidValueError(f"{kind}에는 {unit} 단위를 쓸 수 없습니다.")
    keys = _MEASURE_COORD_KEYS[kind]
    if not isinstance(coords, dict) or set(coords) != set(keys):
        raise InvalidValueError(f"{kind}의 coords 키는 {keys}여야 합니다: {coords!r}")
    clean = {k: _finite(coords[k], f"coords.{k}") for k in keys}
    if any(v < 0 for v in clean.values()):
        raise InvalidValueError("좌표는 0 이상이어야 합니다.")
    val = _finite(value, "value")
    if val <= 0:
        raise InvalidValueError("value는 0보다 커야 합니다.")
    if kind == "distance":
        if width is not None or height is not None:
            raise InvalidValueError("거리 측정에는 width, height가 없습니다.")
        w = h = None
    else:
        w, h = _finite(width, "width"), _finite(height, "height")
        if w <= 0 or h <= 0:
            raise InvalidValueError("width, height는 0보다 커야 합니다.")
    spacing = None
    if pixel_spacing is not None:
        if not isinstance(pixel_spacing, (tuple, list)) or len(pixel_spacing) != 2:
            raise InvalidValueError("pixel_spacing은 (행 간격, 열 간격) 두 값이어야 합니다.")
        spacing = (_finite(pixel_spacing[0], "pixel_spacing[0]"), _finite(pixel_spacing[1], "pixel_spacing[1]"))
        if spacing[0] <= 0 or spacing[1] <= 0:
            raise InvalidValueError("pixel_spacing은 0보다 커야 합니다.")
    return kind, clean, val, unit, w, h, spacing  # type: ignore[return-value]


def require_run_kind(kind: object) -> str:
    if kind not in RUN_KINDS:
        raise InvalidValueError(f"kind는 {RUN_KINDS} 중 하나여야 합니다: {kind!r}")
    return kind  # type: ignore[return-value]


def require_run_result_path(result_path: object, kind: str) -> str:
    """처리 결과 경로. 영상 처리는 상대 경로가 반드시 있어야 하고,
    AI 추론(결과 영상 없음)은 None이나 ""이면 ""로 저장한다. 값이 있으면 같은 규칙으로 검사한다."""
    if kind == RUN_KIND_AI and result_path in (None, ""):
        return ""
    return require_rel_path(result_path, "result_path")


def require_note_kind(kind: object) -> str:
    if kind not in NOTE_KINDS:
        raise InvalidValueError(f"kind는 {NOTE_KINDS} 중 하나여야 합니다: {kind!r}")
    return kind  # type: ignore[return-value]


def require_note_meta(meta: object) -> dict[str, Any]:
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise InvalidValueError("meta는 dict여야 합니다.")
    return meta


def require_limit(limit: object) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise InvalidValueError("limit은 1 이상의 정수여야 합니다.")
    return limit


# ---------------------------------------------------------------- 인터페이스


@runtime_checkable
class Repo(Protocol):
    """서비스 계층이 기대하는 저장소. 모든 구현이 같은 행동을 해야 한다."""

    # ---- users

    def put_user(self, uid: str, email: str, role: str) -> UserRecord:
        """없으면 만들고, 있으면 email·role을 바꾼다(created_at은 유지). 로그인 직후 호출해도 안전하다."""
        ...

    def get_user(self, uid: str) -> UserRecord | None: ...

    def list_users(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[UserRecord]:
        """email 오름차순."""
        ...

    def set_user_role(self, uid: str, *, email: str, role: str, actor_uid: str) -> UserRecord:
        """역할 관리 화면용. `put_user`처럼 만들거나 고치고, 역할이 바뀌면 role_history에 한 줄 남긴다.

        - 사용자 문서와 기록은 함께 성공하거나 함께 실패한다.
        - 역할이 그대로면(email만 바뀌어도) 기록을 남기지 않는다.
        - "마지막 관리자" 같은 규칙 검사는 하지 않는다. 그것은 서비스(user_admin)의 일이다.
        """
        ...

    def list_role_history(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[RoleChangeRecord]:
        """created_at 내림차순(최신이 먼저)."""
        ...

    # ---- cases

    def create_case(self, *, exam_type: str, registrant_uid: str, actor_uid: str | None = None) -> CaseRecord:
        """status=received, assignee_uid=None, verdict=None으로 만들고 history에 '등록' 한 줄을 남긴다.

        `actor_uid`를 생략하면 registrant_uid가 실행자로 기록된다.
        """
        ...

    def get_case(self, case_id: str) -> CaseRecord | None: ...

    def list_cases(
        self,
        *,
        status: str | None = None,
        assignee_uid: str | None = None,
        registrant_uid: str | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> list[CaseRecord]:
        """주어진 조건을 모두 만족하는 케이스. created_at 내림차순(최신이 먼저)."""
        ...

    def change_status(
        self,
        case_id: str,
        *,
        to_status: str,
        actor_uid: str,
        event: str,
        reason: str | None = None,
        assignee_uid: str | None = None,
        expected_status: str | None = None,
        verdict: str | None = None,
    ) -> CaseRecord:
        """상태를 바꾸고 history에 한 줄 남긴다(둘은 함께 성공하거나 함께 실패한다).

        - `expected_status`가 주어졌는데 현재 상태와 다르면 `ConflictError`(저장 안 함).
        - `assignee_uid`가 주어지면 담당자도 같이 바꾼다. None이면 담당자는 그대로.
        - `verdict`가 주어지면 케이스의 판정을 바꾸고 history에도 남긴다. None이면 판정은 그대로
          (history의 verdict는 None). 알 수 없는 값은 `InvalidValueError`(저장 안 함).
        - 상태는 이 메서드로만 바뀐다. 전이표 검사는 호출하는 서비스가 한다.
        """
        ...

    # ---- images

    def add_image(
        self,
        *,
        case_id: str,
        rel_path: str,
        fmt: str,
        size_bytes: int,
        sha256: str,
        uploader_uid: str,
        image_id: str | None = None,
        check_codes: Sequence[str] | None = None,
    ) -> ImageRecord:
        """영상 문서를 저장한다(파일 자체가 아니라 경로 문자열만).

        - `image_id`를 생략하면 Repo가 만든다. 주면 그 ID로 저장한다(파일을 먼저 저장하는 업로드용).
        - `check_codes`: 자동 점검 결과. 주면 `needs_check`(문제가 하나라도 있는지)도 함께 저장한다.
        - 문서 ID로 쓸 수 없는 `image_id`는 `InvalidValueError`, 이미 있는 `image_id`는 `ConflictError`.
          어느 경우든 아무것도 저장하지 않는다.
        """
        ...

    def get_image(self, image_id: str) -> ImageRecord | None: ...

    def list_images(self, case_id: str) -> list[ImageRecord]:
        """created_at 오름차순(먼저 올린 것이 먼저)."""
        ...

    def set_image_checks(self, image_id: str, check_codes: Sequence[str]) -> ImageRecord:
        """자동 점검 결과를 (다시) 저장한다. 없는 영상은 `NotFoundError`."""
        ...

    def find_images_by_sha256(self, sha256: str) -> list[ImageRecord]:
        """같은 파일(sha256)로 등록된 영상들(중복 등록 점검용). 잘못된 sha256은 빈 목록."""
        ...

    def list_flagged_images(self) -> list[ImageRecord]:
        """점검에서 문제가 나온(needs_check) 영상들. 케이스 목록의 "점검 필요" 표시에 쓴다."""
        ...

    # ---- annotations

    def add_annotation(
        self,
        *,
        image_id: str,
        x: float,
        y: float,
        width: float,
        height: float,
        label: str,
        author_uid: str,
    ) -> AnnotationRecord: ...

    def get_annotation(self, annotation_id: str) -> AnnotationRecord | None: ...

    def update_annotation(
        self,
        annotation_id: str,
        *,
        x: float | None = None,
        y: float | None = None,
        width: float | None = None,
        height: float | None = None,
        label: str | None = None,
    ) -> AnnotationRecord:
        """None인 항목은 그대로 둔다. 바뀐 값으로 박스를 다시 검사하고 updated_at을 갱신한다."""
        ...

    def delete_annotation(self, annotation_id: str) -> None: ...

    def list_annotations(self, image_id: str) -> list[AnnotationRecord]:
        """created_at 오름차순."""
        ...

    # ---- measurements (거리·넓이 측정)

    def add_measurement(
        self,
        *,
        image_id: str,
        kind: str,
        coords: dict[str, float],
        value: float,
        unit: str,
        pixel_spacing: tuple[float, float] | None,
        author_uid: str,
        width: float | None = None,
        height: float | None = None,
    ) -> MeasurementRecord:
        """측정 한 건을 저장한다. 없는 영상이면 `NotFoundError`, 값이 잘못되면 `InvalidValueError`.

        거리: coords={"x1","y1","x2","y2"}, unit은 mm/px. 넓이: coords={"x","y","width","height"},
        unit은 mm2/px2이고 폭·높이(width, height)가 꼭 있어야 한다.
        """
        ...

    def list_measurements(self, image_id: str) -> list[MeasurementRecord]:
        """created_at 오름차순."""
        ...

    def delete_measurement(self, measurement_id: str) -> None:
        """없는 ID면 `NotFoundError`."""
        ...

    # ---- runs (처리 실행 기록)

    def add_run(
        self,
        *,
        image_id: str,
        algorithm: str,
        version: str,
        params: dict[str, Any],
        roi: dict[str, Any] | None,
        result_path: str | None,
        features: dict[str, Any],
        run_key: str,
        actor_uid: str,
        kind: str = RUN_KIND_IMAGE,
    ) -> RunRecord:
        """`kind`는 기본 영상 처리. 알 수 없는 값은 `InvalidValueError`.

        `result_path`는 영상 처리면 반드시 있어야 하고, AI 추론이면 None이나 ""로 비워 둘 수 있다("" 저장).
        """
        ...

    def get_run(self, run_id: str) -> RunRecord | None: ...

    def find_run(self, image_id: str, run_key: str) -> RunRecord | None:
        """같은 영상·run_key의 기록 중 가장 최근 것. 없으면 None."""
        ...

    def list_runs(self, image_id: str, *, limit: int = DEFAULT_LIST_LIMIT) -> list[RunRecord]:
        """created_at 내림차순(최신이 먼저)."""
        ...

    # ---- notes

    def add_note(
        self,
        *,
        case_id: str,
        body: str,
        author_uid: str,
        kind: str = NOTE_KIND_MEMO,
        replaces_note_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> NoteRecord:
        """글 한 건을 추가한다. 고치거나 지우는 메서드는 없고, 수정은 `replaces_note_id`로 새 판을 추가한다.

        - `kind`는 NOTE_KINDS 중 하나(기본 메모). 알 수 없는 값은 `InvalidValueError`.
        - `replaces_note_id`가 주어졌는데 같은 케이스·같은 종류의 글이 아니면 `InvalidValueError`(저장 안 함).
        - `meta`는 리포트에 쓴 run_id 목록 같은 부가 정보(복사해서 저장한다).
        """
        ...

    def list_notes(self, case_id: str) -> list[NoteRecord]:
        """created_at 오름차순."""
        ...

    # ---- history

    # ---- 케이스 삭제 (관리자 전용 기능. 권한 검사는 서비스가 한다)

    def delete_case(self, case_id: str) -> dict[str, int]:
        """케이스와 딸린 문서(영상, 박스, 측정, 실행 기록, 메모·리포트, 상태 이력)를 모두 지운다.

        - 지운 문서 수를 종류별로 돌려준다(키: `DELETION_COUNT_KEYS`).
        - 케이스가 없으면 `NotFoundError`. 영상 파일은 지우지 않는다(파일은 서비스가 지운다).
        - 다른 케이스의 문서와 삭제 기록(`deletions`)은 건드리지 않는다.
        """
        ...

    def add_deletion(
        self,
        *,
        case_id: str,
        exam_type: str,
        status: str,
        registrant_uid: str,
        reason: str,
        counts: dict[str, int],
        actor_uid: str,
    ) -> DeletionRecord:
        """케이스 삭제 기록을 남긴다."""
        ...

    def list_deletions(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[DeletionRecord]:
        """삭제 기록. 최신이 먼저."""
        ...

    def list_history(self, case_id: str) -> list[HistoryRecord]:
        """created_at 오름차순. 기록은 추가만 되고 고치는 메서드는 없다(케이스를 통째로 지울 때만 함께 지워진다)."""
        ...

