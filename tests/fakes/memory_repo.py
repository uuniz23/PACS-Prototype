"""메모리에 저장하는 가짜 Repo. pytest 전용이다.

Firebase 키가 없는 환경(GitHub Actions)에서 서비스 로직을 테스트하려고 만든다.
앱 실행에는 쓰지 않는다. 키가 없으면 앱은 안내문을 띄우고 멈춘다(가짜로 대신 돌지 않는다).

진짜 구현(FirestoreRepo)과 같은 행동을 하는지는 tests/test_repo_contract.py가
두 구현에 같은 테스트를 돌려서 확인한다.
"""

from __future__ import annotations

import copy
import dataclasses
from datetime import datetime
from collections.abc import Sequence
from typing import Any, Callable, TypeVar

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

T = TypeVar("T")


class InMemoryRepo:
    """`Repo`를 만족하는 메모리 구현. 한 인스턴스가 하나의 빈 데이터베이스다."""

    def __init__(self, clock: Callable[[], datetime] = utcnow):
        self._clock = clock
        self._seq = 0  # 만든 순서. 시각이 같을 때 순서를 정하는 데 쓴다.
        self._users: dict[str, UserRecord] = {}
        self._cases: dict[str, CaseRecord] = {}
        self._images: dict[str, ImageRecord] = {}
        self._annotations: dict[str, AnnotationRecord] = {}
        self._measurements: dict[str, MeasurementRecord] = {}
        self._runs: dict[str, RunRecord] = {}
        self._notes: dict[str, NoteRecord] = {}
        self._history: list[HistoryRecord] = []
        self._role_history: list[RoleChangeRecord] = []
        self._deletions: list[DeletionRecord] = []
        self._order: dict[str, int] = {}  # id -> 만든 순서

    # ------------------------------------------------------------ 내부 도구

    def _stamp(self, key: str) -> None:
        self._seq += 1
        self._order[key] = self._seq

    @staticmethod
    def _out(record: T) -> T:
        # dict 필드까지 복사해서 돌려준다: 받은 쪽이 바꿔도 저장된 값은 그대로.
        return copy.deepcopy(record)

    def _sorted(self, records, key_id, *, newest_first: bool, limit: int | None = None):
        out = sorted(records, key=lambda r: (r.created_at, self._order[key_id(r)]), reverse=newest_first)
        return [self._out(r) for r in (out if limit is None else out[:limit])]

    def _need_case(self, case_id: str) -> CaseRecord:
        case = self._cases.get(case_id)
        if case is None:
            raise NotFoundError(f"case_id를 찾을 수 없습니다: {case_id!r}")
        return case

    def _need_image(self, image_id: str) -> ImageRecord:
        image = self._images.get(image_id)
        if image is None:
            raise NotFoundError(f"image_id를 찾을 수 없습니다: {image_id!r}")
        return image

    def _log(self, case_id, event, from_status, to_status, actor_uid, reason, now, verdict=None) -> None:
        self._history.append(
            HistoryRecord(
                case_id=case_id,
                event=event,
                from_status=from_status,
                to_status=to_status,
                actor_uid=actor_uid,
                reason=reason,
                created_at=now,
                verdict=verdict,
            )
        )
        self._stamp(f"history:{len(self._history) - 1}")

    # ------------------------------------------------------------ users

    def put_user(self, uid: str, email: str, role: str) -> UserRecord:
        require_text(uid, "uid")
        require_text(email, "email")
        require_role(role)
        require_doc_id(uid, "uid")
        old = self._users.get(uid)
        record = UserRecord(uid=uid, email=email, role=role, created_at=old.created_at if old else self._clock())
        self._users[uid] = record
        if old is None:
            self._stamp(uid)
        return self._out(record)

    def get_user(self, uid: str) -> UserRecord | None:
        record = self._users.get(uid)
        return self._out(record) if record else None

    def list_users(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[UserRecord]:
        require_limit(limit)
        return [self._out(u) for u in sorted(self._users.values(), key=lambda u: (u.email, u.uid))[:limit]]

    def set_user_role(self, uid: str, *, email: str, role: str, actor_uid: str) -> UserRecord:
        # 먼저 모두 검사하고, 통과한 뒤에만 저장한다.
        require_doc_id(uid, "uid")
        require_text(email, "email")
        require_role(role)
        require_text(actor_uid, "actor_uid")
        old = self._users.get(uid)
        now = self._clock()
        record = UserRecord(uid=uid, email=email, role=role, created_at=old.created_at if old else now)
        self._users[uid] = record
        if old is None:
            self._stamp(uid)
        from_role = old.role if old else None
        if from_role != role:
            self._role_history.append(
                RoleChangeRecord(
                    change_id=new_id(),
                    uid=uid,
                    email=email,
                    from_role=from_role,
                    to_role=role,
                    actor_uid=actor_uid,
                    created_at=now,
                )
            )
        return self._out(record)

    def list_role_history(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[RoleChangeRecord]:
        require_limit(limit)
        # 쌓인 순서가 곧 시간 순서다. 최신이 먼저.
        return [self._out(r) for r in reversed(self._role_history)][:limit]

    # ------------------------------------------------------------ cases

    def create_case(self, *, exam_type: str, registrant_uid: str, actor_uid: str | None = None) -> CaseRecord:
        require_text(exam_type, "exam_type")
        require_query_text(registrant_uid, "registrant_uid")
        if actor_uid is not None:
            require_text(actor_uid, "actor_uid")
        now = self._clock()
        case = CaseRecord(
            case_id=new_id(),
            exam_type=exam_type,
            status=STATUS_RECEIVED,
            registrant_uid=registrant_uid,
            assignee_uid=None,
            created_at=now,
            updated_at=now,
        )
        self._cases[case.case_id] = case
        self._stamp(case.case_id)
        self._log(case.case_id, "register", None, STATUS_RECEIVED, actor_uid or registrant_uid, None, now)
        return self._out(case)

    def get_case(self, case_id: str) -> CaseRecord | None:
        record = self._cases.get(case_id)
        return self._out(record) if record else None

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
        hits = [
            c
            for c in self._cases.values()
            if (status is None or c.status == status)
            and (assignee_uid is None or c.assignee_uid == assignee_uid)
            and (registrant_uid is None or c.registrant_uid == registrant_uid)
        ]
        return self._sorted(hits, lambda c: c.case_id, newest_first=True, limit=limit)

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
        # 먼저 모두 검사하고, 통과한 뒤에만 저장한다(중간에 실패해도 반쪽 저장이 없게).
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
        case = self._need_case(case_id)
        if expected_status is not None and case.status != expected_status:
            raise ConflictError(f"현재 상태가 {case.status!r}이어서 {expected_status!r} 기대와 다릅니다.")
        now = self._clock()
        updated = dataclasses.replace(
            case,
            status=to_status,
            assignee_uid=assignee_uid if assignee_uid is not None else case.assignee_uid,
            verdict=verdict if verdict is not None else case.verdict,
            updated_at=now,
        )
        self._cases[case_id] = updated
        self._log(case_id, event, case.status, to_status, actor_uid, reason, now, verdict)
        return self._out(updated)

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
        codes = None if check_codes is None else require_check_codes(check_codes)
        require_text(fmt, "fmt")
        require_size(size_bytes)
        require_sha256(sha256)
        require_text(uploader_uid, "uploader_uid")
        if image_id is not None:
            require_doc_id(image_id, "image_id")
        self._need_case(case_id)
        if image_id is None:
            image_id = new_id()
        elif image_id in self._images:
            raise ConflictError(f"이미 있는 image_id입니다: {image_id!r}")
        image = ImageRecord(
            image_id=image_id,
            case_id=case_id,
            rel_path=rel_path,
            fmt=fmt,
            size_bytes=size_bytes,
            sha256=sha256,
            uploader_uid=uploader_uid,
            created_at=self._clock(),
            check_codes=codes,
        )
        self._images[image.image_id] = image
        self._stamp(image.image_id)
        return self._out(image)

    def get_image(self, image_id: str) -> ImageRecord | None:
        record = self._images.get(image_id)
        return self._out(record) if record else None

    def list_images(self, case_id: str) -> list[ImageRecord]:
        hits = [i for i in self._images.values() if i.case_id == case_id]
        return self._sorted(hits, lambda i: i.image_id, newest_first=False)

    def set_image_checks(self, image_id: str, check_codes: Sequence[str]) -> ImageRecord:
        codes = require_check_codes(check_codes)
        image = self._images.get(image_id)
        if image is None:
            raise NotFoundError(f"image_id를 찾을 수 없습니다: {image_id!r}")
        image = dataclasses.replace(image, check_codes=codes)
        self._images[image_id] = image
        return self._out(image)

    def find_images_by_sha256(self, sha256: str) -> list[ImageRecord]:
        if not is_sha256(sha256):
            return []
        hits = [i for i in self._images.values() if i.sha256 == sha256]
        return self._sorted(hits, lambda i: i.image_id, newest_first=False)

    def list_flagged_images(self) -> list[ImageRecord]:
        hits = [i for i in self._images.values() if i.check_codes]
        return self._sorted(hits, lambda i: i.image_id, newest_first=False)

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
        self._need_image(image_id)
        now = self._clock()
        ann = AnnotationRecord(
            annotation_id=new_id(),
            image_id=image_id,
            x=bx,
            y=by,
            width=bw,
            height=bh,
            label=label,
            author_uid=author_uid,
            created_at=now,
            updated_at=now,
        )
        self._annotations[ann.annotation_id] = ann
        self._stamp(ann.annotation_id)
        return self._out(ann)

    def get_annotation(self, annotation_id: str) -> AnnotationRecord | None:
        record = self._annotations.get(annotation_id)
        return self._out(record) if record else None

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
        old = self._annotations.get(annotation_id)
        if old is None:
            raise NotFoundError(f"annotation_id를 찾을 수 없습니다: {annotation_id!r}")
        bx, by, bw, bh = require_box(
            old.x if x is None else x,
            old.y if y is None else y,
            old.width if width is None else width,
            old.height if height is None else height,
        )
        if label is not None:
            require_text(label, "label")
        updated = dataclasses.replace(
            old, x=bx, y=by, width=bw, height=bh, label=old.label if label is None else label, updated_at=self._clock()
        )
        self._annotations[annotation_id] = updated
        return self._out(updated)

    def delete_annotation(self, annotation_id: str) -> None:
        if annotation_id not in self._annotations:
            raise NotFoundError(f"annotation_id를 찾을 수 없습니다: {annotation_id!r}")
        del self._annotations[annotation_id]
        self._order.pop(annotation_id, None)

    def list_annotations(self, image_id: str) -> list[AnnotationRecord]:
        hits = [a for a in self._annotations.values() if a.image_id == image_id]
        return self._sorted(hits, lambda a: a.annotation_id, newest_first=False)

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
        self._need_image(image_id)
        record = MeasurementRecord(
            measurement_id=new_id(), image_id=image_id, kind=kind, coords=coords, value=value, unit=unit,
            width=width, height=height, pixel_spacing=spacing, author_uid=author_uid, created_at=self._clock(),
        )
        self._measurements[record.measurement_id] = record
        self._stamp(record.measurement_id)
        return self._out(record)

    def list_measurements(self, image_id: str) -> list[MeasurementRecord]:
        hits = [m for m in self._measurements.values() if m.image_id == image_id]
        return self._sorted(hits, lambda m: m.measurement_id, newest_first=False)

    def delete_measurement(self, measurement_id: str) -> None:
        if measurement_id not in self._measurements:
            raise NotFoundError(f"measurement_id를 찾을 수 없습니다: {measurement_id!r}")
        del self._measurements[measurement_id]
        self._order.pop(measurement_id, None)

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
        self._need_image(image_id)
        run = RunRecord(
            run_id=new_id(),
            image_id=image_id,
            algorithm=algorithm,
            version=version,
            params=copy.deepcopy(params),
            roi=copy.deepcopy(roi),
            result_path=result_path,
            features=copy.deepcopy(features),
            run_key=run_key,
            actor_uid=actor_uid,
            created_at=self._clock(),
            kind=kind,
        )
        self._runs[run.run_id] = run
        self._stamp(run.run_id)
        return self._out(run)

    def get_run(self, run_id: str) -> RunRecord | None:
        record = self._runs.get(run_id)
        return self._out(record) if record else None

    def find_run(self, image_id: str, run_key: str) -> RunRecord | None:
        hits = [r for r in self._runs.values() if r.image_id == image_id and r.run_key == run_key]
        found = self._sorted(hits, lambda r: r.run_id, newest_first=True, limit=1)
        return found[0] if found else None

    def list_runs(self, image_id: str, *, limit: int = DEFAULT_LIST_LIMIT) -> list[RunRecord]:
        require_limit(limit)
        hits = [r for r in self._runs.values() if r.image_id == image_id]
        return self._sorted(hits, lambda r: r.run_id, newest_first=True, limit=limit)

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
        self._need_case(case_id)
        if replaces_note_id is not None:
            old = self._notes.get(replaces_note_id) if isinstance(replaces_note_id, str) else None
            if old is None or old.case_id != case_id or old.kind != kind:
                raise InvalidValueError("replaces_note_id는 같은 케이스·같은 종류의 기존 글이어야 합니다.")
        note = NoteRecord(
            note_id=new_id(),
            case_id=case_id,
            body=body,
            author_uid=author_uid,
            created_at=self._clock(),
            kind=kind,
            replaces_note_id=replaces_note_id,
            meta=copy.deepcopy(meta),
        )
        self._notes[note.note_id] = note
        self._stamp(note.note_id)
        return self._out(note)

    def list_notes(self, case_id: str) -> list[NoteRecord]:
        hits = [n for n in self._notes.values() if n.case_id == case_id]
        return self._sorted(hits, lambda n: n.note_id, newest_first=False)

    # ------------------------------------------------------------ history

    # ------------------------------------------------------------ 케이스 삭제

    def delete_case(self, case_id: str) -> dict[str, int]:
        self._need_case(case_id)
        image_ids = {i.image_id for i in self._images.values() if i.case_id == case_id}
        by_image = {
            "annotations": self._annotations,
            "measurements": self._measurements,
            "runs": self._runs,
        }
        counts = {key: 0 for key in DELETION_COUNT_KEYS}
        for name, store in by_image.items():
            gone = [k for k, r in store.items() if r.image_id in image_ids]
            for k in gone:
                del store[k]
            counts[name] = len(gone)
        for name, store in (("images", self._images), ("notes", self._notes)):
            gone = [k for k, r in store.items() if r.case_id == case_id]
            for k in gone:
                del store[k]
            counts[name] = len(gone)
        before = len(self._history)
        self._history = [h for h in self._history if h.case_id != case_id]
        counts["history"] = before - len(self._history)
        del self._cases[case_id]
        return counts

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
        record = DeletionRecord(
            deletion_id=new_id(),
            case_id=case_id,
            exam_type=exam_type,
            status=status,
            registrant_uid=registrant_uid,
            reason=reason,
            counts={str(k): int(v) for k, v in counts.items()},
            actor_uid=actor_uid,
            created_at=self._clock(),
        )
        self._deletions.append(record)
        return self._out(record)

    def list_deletions(self, *, limit: int = DEFAULT_LIST_LIMIT) -> list[DeletionRecord]:
        require_limit(limit)
        return [self._out(r) for r in reversed(self._deletions)][:limit]

    def list_history(self, case_id: str) -> list[HistoryRecord]:
        # 쌓인 순서가 곧 시간 순서다.
        return [self._out(h) for h in self._history if h.case_id == case_id]
