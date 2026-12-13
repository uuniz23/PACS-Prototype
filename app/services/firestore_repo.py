"""Cloud Firestore에 저장하는 Repo 구현 (실제 서비스용).

`app/services/repo.py`의 `Repo` 약속을 지킨다. 어떤 행동을 해야 하는지는 그 파일과
`tests/test_repo_contract.py`가 정한다. 이 파일은 "Firestore로 어떻게 하는가"만 맡는다.

## 컬렉션 (design.md 3절)

    users, cases, images, annotations, measurements, runs, notes, history, role_history

문서 ID는 레코드 ID(`case_id` 등)와 같고, 같은 값이 필드로도 들어 있다(`users`는 uid).
`history`와 `role_history`는 자동 ID를 쓴다. `prefix`를 주면 컬렉션 이름 앞에 붙는다(테스트가 진짜 데이터와
섞이지 않게 `test_ab12cd34_` 같은 접두어를 쓴다).

## 이 파일의 설계 규칙

1. **복합 색인을 만들지 않는다.** Firestore는 `where`(같다) 조건과 다른 필드의 `order_by`를
   한 질의에 쓰면 복합 색인이 필요하다. 색인은 콘솔에서 따로 만들어야 하고 팀원 모두의
   프로젝트에서 빠지기 쉽다. 그래서
   - 조건이 있는 목록은 `where(같다)`만 걸어(여러 개여도 색인 없이 된다) 가져온 뒤
     파이썬에서 정렬하고 `limit`만큼 자른다.
   - 조건이 없는 목록만 `order_by` + `limit`을 서버에서 한다(단일 필드 색인은 자동).
2. **한 번에 가져오는 문서 수에 상한이 있다**(`SCAN_LIMIT`). 무료 요금제 읽기 한도 때문이다.
   한 케이스의 영상·메모, 한 영상의 박스·실행 기록이 이 수를 넘기는 일은 이 프로젝트 규모에서
   없다고 보고, 넘기면 오래된 문서가 빠질 수 있다.
3. **원자성**: 케이스 등록(케이스 + history)은 batch, 상태 변경(케이스 + history),
   역할 변경(사용자 + role_history), 영상 등록(케이스 확인 + 같은 ID 없음 확인)은 transaction으로 쓴다.
   나머지는 문서 하나를 쓰거나 "부모 확인 → 쓰기" 순서이며, 케이스·영상은 지우지 않으므로 이 정도로 충분하다.
4. 시각은 서버 시각이 아니라 이 프로세스의 UTC 시각을 쓴다(`InMemoryRepo`와 같은 규칙).
5. `firebase_admin`·`google.cloud`는 이 파일에서 **import하지 않는다.** 필요한 두 가지
   (`FieldFilter`, `transactional`)만 처음 쓸 때 불러온다. 그래서 SDK가 없는 환경에서도
   이 파일을 import하고 가짜 클라이언트로 테스트할 수 있다.

## 알려진 한계

- 네트워크·권한 오류는 SDK의 예외(`google.api_core.exceptions`)가 그대로 올라온다.
  화면 쪽에서 최상위에서 한 번 받아 "잠시 후 다시 시도" 안내를 띄운다.
- `params`/`features`/`roi`의 값은 Firestore가 저장할 수 있는 타입(문자열, 숫자, 불리언,
  None, 리스트, dict)이어야 하고 dict 키는 비어 있지 않은 문자열이어야 한다.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from app.services.repo import (
    DELETION_COUNT_KEYS,
    DeletionRecord,
    DEFAULT_LIST_LIMIT,
    AnnotationRecord,
    CaseRecord,
    ConflictError,
    HistoryRecord,
    ImageRecord,
    InvalidValueError,
    MeasurementRecord,
    NOTE_KIND_MEMO,
    NoteRecord,
    NotFoundError,
    RoleChangeRecord,
    RUN_KIND_IMAGE,
    RunRecord,
    STATUS_RECEIVED,
    UserRecord,
    fits_query,
    is_valid_id,
    new_id,
    require_box,
    require_doc_id,
    require_limit,
    require_measurement,
    require_note_kind,
    require_note_meta,
    require_rel_path,
    require_run_result_path,
    require_role,
    require_run_kind,
    is_sha256,
    require_check_codes,
    require_sha256,
    require_size,
    require_status,
    require_query_text,
    require_text,
    require_verdict,
    utcnow,
)

_ASC = "ASCENDING"
_DESC = "DESCENDING"


def _queryable_id(value: object) -> bool:
    """where(==) 조건에 쓸 ID로 존재할 수 있는 값인가. 아니면 일치하는 문서가 있을 수 없다."""
    return is_valid_id(value) and fits_query(value)


def _load_sdk() -> SimpleNamespace:
    """Firestore SDK에서 쓰는 두 가지를 불러온다. SDK가 없으면 ImportError."""
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_query import FieldFilter

    return SimpleNamespace(FieldFilter=FieldFilter, transactional=firestore.transactional)


def _dt(value: datetime) -> datetime:
    """Firestore가 돌려주는 시각(DatetimeWithNanoseconds)을 평범한 UTC datetime으로 바꾼다."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc)
    return datetime(
        value.year, value.month, value.day, value.hour, value.minute, value.second, value.microsecond,
        tzinfo=timezone.utc,
    )


# ---------------------------------------------------------------- 문서 <-> 레코드


def _user(d: dict) -> UserRecord:
    return UserRecord(uid=d["uid"], email=d["email"], role=d["role"], created_at=_dt(d["created_at"]))


def _case(d: dict) -> CaseRecord:
    return CaseRecord(
        case_id=d["case_id"],
        exam_type=d["exam_type"],
        status=d["status"],
        registrant_uid=d["registrant_uid"],
        assignee_uid=d["assignee_uid"],
        created_at=_dt(d["created_at"]),
        updated_at=_dt(d["updated_at"]),
        verdict=d.get("verdict"),  # 판정 필드가 생기기 전에 저장된 문서에는 없다
    )


def _image(d: dict) -> ImageRecord:
    return ImageRecord(
        image_id=d["image_id"],
        case_id=d["case_id"],
        rel_path=d["rel_path"],
        fmt=d["fmt"],
        size_bytes=d["size_bytes"],
        sha256=d["sha256"],
        uploader_uid=d["uploader_uid"],
        created_at=_dt(d["created_at"]),
        check_codes=tuple(d["check_codes"]) if isinstance(d.get("check_codes"), list) else None,
    )


def _annotation(d: dict) -> AnnotationRecord:
    return AnnotationRecord(
        annotation_id=d["annotation_id"],
        image_id=d["image_id"],
        x=float(d["x"]),
        y=float(d["y"]),
        width=float(d["width"]),
        height=float(d["height"]),
        label=d["label"],
        author_uid=d["author_uid"],
        created_at=_dt(d["created_at"]),
        updated_at=_dt(d["updated_at"]),
    )


def _measurement(d: dict) -> MeasurementRecord:
    spacing = d.get("pixel_spacing")
    return MeasurementRecord(
        measurement_id=d["measurement_id"],
        image_id=d["image_id"],
        kind=d["kind"],
        coords={k: float(v) for k, v in d["coords"].items()},
        value=float(d["value"]),
        unit=d["unit"],
        width=None if d.get("width") is None else float(d["width"]),
        height=None if d.get("height") is None else float(d["height"]),
        pixel_spacing=None if spacing is None else (float(spacing[0]), float(spacing[1])),
        author_uid=d["author_uid"],
        created_at=_dt(d["created_at"]),
    )


def _run(d: dict) -> RunRecord:
    return RunRecord(
        run_id=d["run_id"],
        image_id=d["image_id"],
        algorithm=d["algorithm"],
        version=d["version"],
        params=copy.deepcopy(d["params"]),
        roi=copy.deepcopy(d["roi"]),
        result_path=d["result_path"],
        features=copy.deepcopy(d["features"]),
        run_key=d["run_key"],
        actor_uid=d["actor_uid"],
        created_at=_dt(d["created_at"]),
        kind=d.get("kind", RUN_KIND_IMAGE),  # kind가 생기기 전에 저장된 기록은 영상 처리다
    )


def _note(d: dict) -> NoteRecord:
    return NoteRecord(
        note_id=d["note_id"],
        case_id=d["case_id"],
        body=d["body"],
        author_uid=d["author_uid"],
        created_at=_dt(d["created_at"]),
        kind=d.get("kind", NOTE_KIND_MEMO),  # kind가 생기기 전에 저장된 글은 메모다
        replaces_note_id=d.get("replaces_note_id"),
        meta=copy.deepcopy(d.get("meta") or {}),
    )


def _history(d: dict) -> HistoryRecord:
    return HistoryRecord(
        case_id=d["case_id"],
        event=d["event"],
        from_status=d["from_status"],
        to_status=d["to_status"],
        actor_uid=d["actor_uid"],
        reason=d["reason"],
        created_at=_dt(d["created_at"]),
        verdict=d.get("verdict"),  # 판정 필드가 생기기 전의 기록에는 없다
    )


def _role_change(d: dict) -> RoleChangeRecord:
    return RoleChangeRecord(
        change_id=d["change_id"],
        uid=d["uid"],
        email=d["email"],
        from_role=d["from_role"],
        to_role=d["to_role"],
        actor_uid=d["actor_uid"],
        created_at=_dt(d["created_at"]),
    )


def _deletion(d: dict) -> DeletionRecord:
    return DeletionRecord(
        deletion_id=d["deletion_id"],
        case_id=d["case_id"],
        exam_type=d["exam_type"],
        status=d["status"],
        registrant_uid=d["registrant_uid"],
        reason=d["reason"],
        counts={str(k): int(v) for k, v in (d.get("counts") or {}).items()},
        actor_uid=d["actor_uid"],
        created_at=_dt(d["created_at"]),
    )


def _history_doc(case_id, event, from_status, to_status, actor_uid, reason, now, verdict=None) -> dict:
    return {
        "case_id": case_id,
        "event": event,
        "from_status": from_status,
        "to_status": to_status,
        "actor_uid": actor_uid,
        "reason": reason,
        "created_at": now,
        "verdict": verdict,
    }


# ---------------------------------------------------------------- 구현


class FirestoreRepo:
    """`Repo`를 만족하는 Firestore 구현.

    `client`는 `firestore.client()`가 돌려주는 Client다(만드는 곳: `firebase_client.py`).
    `sdk`는 테스트에서 가짜를 끼우려는 용도이며 평소에는 생략한다.
    """

    SCAN_LIMIT = 2000
    COLLECTIONS = (
        "users", "cases", "images", "annotations", "measurements", "runs", "notes", "history", "role_history",
        "deletions",
    )
    BATCH_SIZE = 400  # Firestore batch 한 번에 500건까지. 여유를 둔다.

    def __init__(self, client: Any, *, prefix: str = "", sdk: Any = None):
        self._db = client
        self._prefix = prefix
        self._sdk_obj = sdk

    # ------------------------------------------------------------ 내부 도구

    @property
    def collection_names(self) -> tuple[str, ...]:
        """접두어가 붙은 실제 컬렉션 이름들(테스트 정리용)."""
        return tuple(self._prefix + name for name in self.COLLECTIONS)

    def _sdk(self) -> Any:
        if self._sdk_obj is None:
            self._sdk_obj = _load_sdk()
        return self._sdk_obj

    def _col(self, name: str):
        return self._db.collection(self._prefix + name)

    def _doc(self, name: str, doc_id: str):
        # 마지막 방어선: 쓸 수 없는 ID(특히 '/' 포함)가 SDK까지 가면 오류가 나거나 다른 경로를 가리킨다.
        require_doc_id(doc_id, f"{name} 문서 ID")
        return self._col(name).document(doc_id)

    def _get_dict(self, name: str, doc_id: str) -> dict | None:
        if not is_valid_id(doc_id):  # 존재할 수 없는 ID는 없는 문서와 같다
            return None
        snap = self._doc(name, doc_id).get()
        return snap.to_dict() if snap.exists else None

    def _need(self, name: str, doc_id: str, label: str) -> dict:
        data = self._get_dict(name, doc_id)
        if data is None:
            raise NotFoundError(f"{label}를 찾을 수 없습니다: {doc_id!r}")
        return data

    def _where(self, name: str, **equals: Any):
        """같다(==) 조건만 건다. 여러 개여도 복합 색인이 필요 없다."""
        query = self._col(name)
        ff = self._sdk().FieldFilter
        for field, value in equals.items():
            query = query.where(filter=ff(field, "==", value))
        return query

    def _scan(self, query) -> list[dict]:
        return [snap.to_dict() for snap in query.limit(self.SCAN_LIMIT).stream()]

    def _refs(self, query) -> list:
        """조건에 맞는 문서의 참조(지우기용). 문서 ID가 자동 ID인 history도 이렇게 찾는다."""
        return [snap.reference for snap in query.limit(self.SCAN_LIMIT).stream()]

    def _delete_refs(self, refs: list) -> None:
        for start in range(0, len(refs), self.BATCH_SIZE):
            batch = self._db.batch()
            for ref in refs[start:start + self.BATCH_SIZE]:
                batch.delete(ref)
            batch.commit()

    @staticmethod
    def _by_created(records: list, *, newest_first: bool) -> list:
        return sorted(records, key=lambda r: r.created_at, reverse=newest_first)

    # ------------------------------------------------------------ users

    def put_user(self, uid: str, email: str, role: str) -> UserRecord:
        require_text(uid, "uid")
        require_text(email, "email")
        require_role(role)
        require_doc_id(uid, "uid")
        ref = self._doc("users", uid)
        snap = ref.get()
        if snap.exists:
            ref.update({"email": email, "role": role})
            data = {**snap.to_dict(), "email": email, "role": role}
        else:
            data = {"uid": uid, "email": email, "role": role, "created_at": utcnow()}
            ref.set(data)
        return _user(data)

    def get_user(self, uid: str) -> UserRecord | None:
        data = self._get_dict("users", uid)
        return _user(data) if data else None

    def list_users(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[UserRecord]:
        require_limit(limit)
        query = self._col("users").order_by("email", direction=_ASC).limit(limit)
        return [_user(snap.to_dict()) for snap in query.stream()]

    def set_user_role(self, uid: str, *, email: str, role: str, actor_uid: str) -> UserRecord:
        require_doc_id(uid, "uid")
        require_text(email, "email")
        require_role(role)
        require_text(actor_uid, "actor_uid")
        user_ref = self._doc("users", uid)
        change_ref = self._col("role_history").document()
        now = utcnow()

        @self._sdk().transactional
        def run(transaction) -> dict:
            snap = user_ref.get(transaction=transaction)
            old = snap.to_dict() if snap.exists else None
            if old is None:
                data = {"uid": uid, "email": email, "role": role, "created_at": now}
                transaction.set(user_ref, data)
            else:
                data = {**old, "email": email, "role": role}
                transaction.update(user_ref, {"email": email, "role": role})
            from_role = old["role"] if old else None
            if from_role != role:
                transaction.set(
                    change_ref,
                    {
                        "change_id": change_ref.id,
                        "uid": uid,
                        "email": email,
                        "from_role": from_role,
                        "to_role": role,
                        "actor_uid": actor_uid,
                        "created_at": now,
                    },
                )
            return data

        return _user(run(self._db.transaction()))

    def list_role_history(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[RoleChangeRecord]:
        require_limit(limit)
        query = self._col("role_history").order_by("created_at", direction=_DESC).limit(limit)
        return [_role_change(snap.to_dict()) for snap in query.stream()]

    # ------------------------------------------------------------ cases

    def create_case(self, *, exam_type: str, registrant_uid: str, actor_uid: str | None = None) -> CaseRecord:
        require_text(exam_type, "exam_type")
        require_query_text(registrant_uid, "registrant_uid")
        if actor_uid is not None:
            require_text(actor_uid, "actor_uid")
        now = utcnow()
        data = {
            "case_id": new_id(),
            "exam_type": exam_type,
            "status": STATUS_RECEIVED,
            "registrant_uid": registrant_uid,
            "assignee_uid": None,
            "verdict": None,
            "created_at": now,
            "updated_at": now,
        }
        batch = self._db.batch()
        batch.set(self._doc("cases", data["case_id"]), data)
        batch.set(
            self._col("history").document(),
            _history_doc(data["case_id"], "register", None, STATUS_RECEIVED, actor_uid or registrant_uid, None, now),
        )
        batch.commit()
        return _case(data)

    def get_case(self, case_id: str) -> CaseRecord | None:
        data = self._get_dict("cases", case_id)
        return _case(data) if data else None

    def list_cases(
        self,
        *,
        status: str | None = None,
        assignee_uid: str | None = None,
        registrant_uid: str | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> list[CaseRecord]:
        require_limit(limit)
        if status is not None:
            require_status(status)
        for uid in (assignee_uid, registrant_uid):
            if uid is not None and not fits_query(uid):  # 저장할 수 없는 값이므로 일치하는 케이스도 없다
                return []
        equals = {
            k: v
            for k, v in (("status", status), ("assignee_uid", assignee_uid), ("registrant_uid", registrant_uid))
            if v is not None
        }
        if not equals:
            query = self._col("cases").order_by("created_at", direction=_DESC).limit(limit)
            return [_case(snap.to_dict()) for snap in query.stream()]
        cases = [_case(d) for d in self._scan(self._where("cases", **equals))]
        return self._by_created(cases, newest_first=True)[:limit]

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
        require_status(to_status, "to_status")
        require_text(actor_uid, "actor_uid")
        require_text(event, "event")
        if reason is not None:
            require_text(reason, "reason")
        if assignee_uid is not None:
            require_query_text(assignee_uid, "assignee_uid")
        if expected_status is not None:
            require_status(expected_status, "expected_status")
        if verdict is not None:
            require_verdict(verdict)

        if not is_valid_id(case_id):
            raise NotFoundError(f"case_id를 찾을 수 없습니다: {case_id!r}")
        case_ref = self._doc("cases", case_id)
        history_ref = self._col("history").document()
        now = utcnow()

        @self._sdk().transactional
        def run(transaction) -> dict:
            snap = case_ref.get(transaction=transaction)
            if not snap.exists:
                raise NotFoundError(f"case_id를 찾을 수 없습니다: {case_id!r}")
            current = snap.to_dict()
            if expected_status is not None and current["status"] != expected_status:
                raise ConflictError(f"현재 상태가 {current['status']!r}이어서 {expected_status!r} 기대와 다릅니다.")
            changes: dict[str, Any] = {"status": to_status, "updated_at": now}
            if assignee_uid is not None:
                changes["assignee_uid"] = assignee_uid
            if verdict is not None:
                changes["verdict"] = verdict
            transaction.update(case_ref, changes)
            transaction.set(
                history_ref,
                _history_doc(case_id, event, current["status"], to_status, actor_uid, reason, now, verdict),
            )
            return {**current, **changes}

        return _case(run(self._db.transaction()))

    # ------------------------------------------------------------ images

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
        require_rel_path(rel_path, "rel_path")
        require_text(fmt, "fmt")
        require_size(size_bytes)
        require_sha256(sha256)
        require_text(uploader_uid, "uploader_uid")
        codes = None if check_codes is None else require_check_codes(check_codes)
        if image_id is not None:
            require_doc_id(image_id, "image_id")
        if not is_valid_id(case_id):
            raise NotFoundError(f"case_id를 찾을 수 없습니다: {case_id!r}")
        case_ref = self._doc("cases", case_id)
        image_ref = self._doc("images", image_id or new_id())
        data = {
            "image_id": image_ref.id,
            "case_id": case_id,
            "rel_path": rel_path,
            "fmt": fmt,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "uploader_uid": uploader_uid,
            "created_at": utcnow(),
        }
        if codes is not None:  # needs_check는 "점검 필요" 영상만 == 조건으로 찾으려고 따로 둔다
            data.update(check_codes=list(codes), needs_check=bool(codes))

        # 케이스 확인과 "같은 image_id가 없을 때만 저장"을 한 transaction에서 한다.
        # 두 사람이 같은 ID로 동시에 저장해도 하나만 성공한다.
        @self._sdk().transactional
        def run(transaction) -> None:
            if not case_ref.get(transaction=transaction).exists:
                raise NotFoundError(f"case_id를 찾을 수 없습니다: {case_id!r}")
            if image_ref.get(transaction=transaction).exists:
                raise ConflictError(f"이미 있는 image_id입니다: {image_ref.id!r}")
            transaction.set(image_ref, data)

        run(self._db.transaction())
        return _image(data)

    def get_image(self, image_id: str) -> ImageRecord | None:
        data = self._get_dict("images", image_id)
        return _image(data) if data else None

    def list_images(self, case_id: str) -> list[ImageRecord]:
        if not _queryable_id(case_id):
            return []
        images = [_image(d) for d in self._scan(self._where("images", case_id=case_id))]
        return self._by_created(images, newest_first=False)

    def set_image_checks(self, image_id: str, check_codes: Sequence[str]) -> ImageRecord:
        codes = require_check_codes(check_codes)
        data = self._need("images", image_id, "image_id")
        changes = {"check_codes": list(codes), "needs_check": bool(codes)}
        self._doc("images", image_id).update(changes)
        return _image({**data, **changes})

    def find_images_by_sha256(self, sha256: str) -> list[ImageRecord]:
        if not is_sha256(sha256):
            return []
        images = [_image(d) for d in self._scan(self._where("images", sha256=sha256))]
        return self._by_created(images, newest_first=False)

    def list_flagged_images(self) -> list[ImageRecord]:
        images = [_image(d) for d in self._scan(self._where("images", needs_check=True))]
        return self._by_created(images, newest_first=False)

    # ------------------------------------------------------------ annotations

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
    ) -> AnnotationRecord:
        bx, by, bw, bh = require_box(x, y, width, height)
        require_text(label, "label")
        require_text(author_uid, "author_uid")
        self._need("images", image_id, "image_id")
        now = utcnow()
        data = {
            "annotation_id": new_id(),
            "image_id": image_id,
            "x": bx,
            "y": by,
            "width": bw,
            "height": bh,
            "label": label,
            "author_uid": author_uid,
            "created_at": now,
            "updated_at": now,
        }
        self._doc("annotations", data["annotation_id"]).set(data)
        return _annotation(data)

    def get_annotation(self, annotation_id: str) -> AnnotationRecord | None:
        data = self._get_dict("annotations", annotation_id)
        return _annotation(data) if data else None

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
        old = self._need("annotations", annotation_id, "annotation_id")
        bx, by, bw, bh = require_box(
            old["x"] if x is None else x,
            old["y"] if y is None else y,
            old["width"] if width is None else width,
            old["height"] if height is None else height,
        )
        if label is not None:
            require_text(label, "label")
        changes = {
            "x": bx,
            "y": by,
            "width": bw,
            "height": bh,
            "label": old["label"] if label is None else label,
            "updated_at": utcnow(),
        }
        self._doc("annotations", annotation_id).update(changes)
        return _annotation({**old, **changes})

    def delete_annotation(self, annotation_id: str) -> None:
        self._need("annotations", annotation_id, "annotation_id")
        self._doc("annotations", annotation_id).delete()

    def list_annotations(self, image_id: str) -> list[AnnotationRecord]:
        if not _queryable_id(image_id):
            return []
        anns = [_annotation(d) for d in self._scan(self._where("annotations", image_id=image_id))]
        return self._by_created(anns, newest_first=False)

    # ------------------------------------------------------------ measurements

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
        kind, coords, value, unit, width, height, spacing = require_measurement(
            kind, coords, value, unit, width, height, pixel_spacing
        )
        require_text(author_uid, "author_uid")
        self._need("images", image_id, "image_id")
        data = {
            "measurement_id": new_id(),
            "image_id": image_id,
            "kind": kind,
            "coords": coords,
            "value": value,
            "unit": unit,
            "width": width,
            "height": height,
            # Firestore 배열로 저장한다(튜플은 리스트로 바뀐다).
            "pixel_spacing": None if spacing is None else list(spacing),
            "author_uid": author_uid,
            "created_at": utcnow(),
        }
        self._doc("measurements", data["measurement_id"]).set(data)
        return _measurement(data)

    def list_measurements(self, image_id: str) -> list[MeasurementRecord]:
        if not _queryable_id(image_id):
            return []
        found = [_measurement(d) for d in self._scan(self._where("measurements", image_id=image_id))]
        return self._by_created(found, newest_first=False)

    def delete_measurement(self, measurement_id: str) -> None:
        self._need("measurements", measurement_id, "measurement_id")
        self._doc("measurements", measurement_id).delete()

    # ------------------------------------------------------------ runs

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
        require_run_kind(kind)
        require_text(algorithm, "algorithm")
        require_text(version, "version")
        if not isinstance(params, dict):
            raise InvalidValueError("params는 dict여야 합니다.")
        if roi is not None and not isinstance(roi, dict):
            raise InvalidValueError("roi는 dict 또는 None이어야 합니다.")
        result_path = require_run_result_path(result_path, kind)
        if not isinstance(features, dict):
            raise InvalidValueError("features는 dict여야 합니다.")
        require_query_text(run_key, "run_key")
        require_text(actor_uid, "actor_uid")
        self._need("images", image_id, "image_id")
        data = {
            "run_id": new_id(),
            "image_id": image_id,
            "algorithm": algorithm,
            "version": version,
            "params": copy.deepcopy(params),
            "roi": copy.deepcopy(roi),
            "result_path": result_path,
            "features": copy.deepcopy(features),
            "run_key": run_key,
            "actor_uid": actor_uid,
            "kind": kind,
            "created_at": utcnow(),
        }
        self._doc("runs", data["run_id"]).set(data)
        return _run(data)

    def get_run(self, run_id: str) -> RunRecord | None:
        data = self._get_dict("runs", run_id)
        return _run(data) if data else None

    def find_run(self, image_id: str, run_key: str) -> RunRecord | None:
        if not _queryable_id(image_id) or not fits_query(run_key):
            return None
        runs = [_run(d) for d in self._scan(self._where("runs", image_id=image_id, run_key=run_key))]
        newest = self._by_created(runs, newest_first=True)
        return newest[0] if newest else None

    def list_runs(self, image_id: str, *, limit: int = DEFAULT_LIST_LIMIT) -> list[RunRecord]:
        require_limit(limit)
        if not _queryable_id(image_id):
            return []
        runs = [_run(d) for d in self._scan(self._where("runs", image_id=image_id))]
        return self._by_created(runs, newest_first=True)[:limit]

    # ------------------------------------------------------------ notes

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
        require_text(body, "body")
        require_text(author_uid, "author_uid")
        require_note_kind(kind)
        meta = require_note_meta(meta)
        self._need("cases", case_id, "case_id")
        if replaces_note_id is not None:
            old_data = self._get_dict("notes", replaces_note_id)
            if old_data is None or old_data.get("case_id") != case_id or old_data.get("kind", NOTE_KIND_MEMO) != kind:
                raise InvalidValueError("replaces_note_id는 같은 케이스·같은 종류의 기존 글이어야 합니다.")
        data = {
            "note_id": new_id(),
            "case_id": case_id,
            "body": body,
            "author_uid": author_uid,
            "created_at": utcnow(),
            "kind": kind,
            "replaces_note_id": replaces_note_id,
            "meta": copy.deepcopy(meta),
        }
        self._doc("notes", data["note_id"]).set(data)
        return _note(data)

    def list_notes(self, case_id: str) -> list[NoteRecord]:
        if not _queryable_id(case_id):
            return []
        notes = [_note(d) for d in self._scan(self._where("notes", case_id=case_id))]
        return self._by_created(notes, newest_first=False)

    # ------------------------------------------------------------ history

    # ------------------------------------------------------------ 케이스 삭제

    def delete_case(self, case_id: str) -> dict[str, int]:
        self._need("cases", case_id, "case_id")
        image_ids = [d["image_id"] for d in self._scan(self._where("images", case_id=case_id))]
        refs: dict[str, list] = {key: [] for key in DELETION_COUNT_KEYS}
        for image_id in image_ids:
            for name in ("annotations", "measurements", "runs"):
                refs[name] += self._refs(self._where(name, image_id=image_id))
        refs["images"] = self._refs(self._where("images", case_id=case_id))
        refs["notes"] = self._refs(self._where("notes", case_id=case_id))
        refs["history"] = self._refs(self._where("history", case_id=case_id))
        # 딸린 문서를 먼저 지우고 케이스를 마지막에 지운다(중간에 실패하면 케이스가 남아 다시 지울 수 있다).
        self._delete_refs([ref for key in DELETION_COUNT_KEYS for ref in refs[key]])
        self._doc("cases", case_id).delete()
        return {key: len(refs[key]) for key in DELETION_COUNT_KEYS}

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
        require_text(case_id, "case_id")
        require_text(exam_type, "exam_type")
        require_status(status, "status")
        require_text(registrant_uid, "registrant_uid")
        require_text(reason, "reason")
        require_text(actor_uid, "actor_uid")
        ref = self._col("deletions").document()
        data = {
            "deletion_id": ref.id,
            "case_id": case_id,
            "exam_type": exam_type,
            "status": status,
            "registrant_uid": registrant_uid,
            "reason": reason,
            "counts": {str(k): int(v) for k, v in counts.items()},
            "actor_uid": actor_uid,
            "created_at": utcnow(),
        }
        ref.set(data)
        return _deletion(data)

    def list_deletions(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[DeletionRecord]:
        require_limit(limit)
        query = self._col("deletions").order_by("created_at", direction=_DESC).limit(limit)
        return [_deletion(snap.to_dict()) for snap in query.stream()]

    def list_history(self, case_id: str) -> list[HistoryRecord]:
        if not _queryable_id(case_id):
            return []
        entries = [_history(d) for d in self._scan(self._where("history", case_id=case_id))]
        return self._by_created(entries, newest_first=False)
