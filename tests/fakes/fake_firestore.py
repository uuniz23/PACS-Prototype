"""Firestore 클라이언트를 흉내 내는 가짜. pytest 전용이다.

`FirestoreRepo`가 쓰는 부분만 만들었다: collection/document/where(filter=)/order_by/limit/stream,
get/set/update/delete, batch, transaction. 진짜와 같은 제약을 일부러 넣어서
"진짜에서만 터지는" 실수를 CI에서도 잡게 했다.

- `where(filter=FieldFilter(...))`만 받는다(위치 인자 `where("a", "==", 1)`은 거부).
- 같다(==) 조건만 지원한다.
- **where와 order_by를 한 질의에 같이 쓰면 오류**를 낸다. 진짜 Firestore는 이때 복합 색인이
  없으면 실패한다. FirestoreRepo가 색인 없이 동작하는지 확인하는 장치다.
- 저장할 수 없는 타입(set, 객체 등)과 문자열이 아닌 dict 키는 거부한다.
- 읽은 시각은 `FakeTimestamp`(datetime의 하위 클래스, nanosecond 속성 있음)로 돌려준다.
  진짜 SDK의 `DatetimeWithNanoseconds`처럼 평범한 datetime이 아니다.
- 트랜잭션의 쓰기는 끝까지 성공해야 반영되고, 도중에 예외가 나면 모두 버려진다.

진짜 Firestore와 완전히 같지는 않다. 최종 확인은 `RUN_FIRESTORE_TESTS=1`로 진짜 DB에 돌려서 한다.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any


class FakeFirestoreError(Exception):
    """진짜 Firestore라면 실패했을 호출."""


class FakeNotFound(FakeFirestoreError):
    pass


class FakeTimestamp(datetime):
    """진짜 SDK가 돌려주는 DatetimeWithNanoseconds 흉내."""

    nanosecond = 0


@dataclass(frozen=True)
class FakeFieldFilter:
    field_path: str
    op_string: str
    value: Any = None


def _check_storable(value: Any, path: str = "") -> None:
    if value is None or isinstance(value, (bool, int, float, str, bytes, datetime)):
        return
    if isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            _check_storable(item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not k:
                raise FakeFirestoreError(f"dict 키는 비어 있지 않은 문자열이어야 합니다: {path}{k!r}")
            _check_storable(v, f"{path}{k}.")
        return
    raise FakeFirestoreError(f"Firestore에 저장할 수 없는 타입입니다: {path} {type(value).__name__}")


def _normalize(value: Any) -> Any:
    """저장할 때: 깊은 복사 + 시각은 UTC·마이크로초로."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise FakeFirestoreError("시간대 정보 없는 datetime입니다(UTC 시간대를 붙여서 저장해야 합니다).")
        v = value.astimezone(timezone.utc)
        return FakeTimestamp(v.year, v.month, v.day, v.hour, v.minute, v.second, v.microsecond, tzinfo=timezone.utc)
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    return value


def _store_copy(data: dict) -> dict:
    _check_storable(data)
    return copy.deepcopy(_normalize(data))


class FakeSnapshot:
    def __init__(self, ref: "FakeDocumentReference", data: dict | None):
        self.reference = ref
        self.id = ref.id
        self._data = data

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict | None:
        return copy.deepcopy(self._data) if self._data is not None else None


class FakeDocumentReference:
    def __init__(self, db: "FakeFirestore", collection: str, doc_id: str):
        self._db = db
        self._collection = collection
        self.id = doc_id

    def _docs(self) -> dict:
        return self._db._data.setdefault(self._collection, {})

    def get(self, transaction: "FakeTransaction | None" = None) -> FakeSnapshot:
        return FakeSnapshot(self, self._docs().get(self.id))

    def set(self, data: dict) -> None:
        self._docs()[self.id] = _store_copy(data)

    def update(self, changes: dict) -> None:
        if self.id not in self._docs():
            raise FakeNotFound(f"문서가 없습니다: {self._collection}/{self.id}")
        if any("." in k for k in changes):
            raise FakeFirestoreError("점(.)이 든 키는 하위 필드 경로로 해석됩니다. 이 테스트용 가짜는 지원하지 않습니다.")
        merged = {**self._docs()[self.id], **changes}
        self._docs()[self.id] = _store_copy(merged)

    def delete(self) -> None:
        self._docs().pop(self.id, None)


class FakeQuery:
    def __init__(self, db: "FakeFirestore", collection: str, filters=(), orders=(), limit=None):
        self._db = db
        self._collection = collection
        self._filters = tuple(filters)
        self._orders = tuple(orders)
        self._limit = limit

    def _clone(self, **kw) -> "FakeQuery":
        args = dict(filters=self._filters, orders=self._orders, limit=self._limit)
        args.update(kw)
        return FakeQuery(self._db, self._collection, **args)

    def where(self, *args, filter: FakeFieldFilter | None = None, **kwargs) -> "FakeQuery":
        if args or kwargs or filter is None:
            raise FakeFirestoreError("where(filter=FieldFilter(...)) 형태만 사용합니다(위치 인자 방식은 경고 대상).")
        if filter.op_string != "==":
            raise FakeFirestoreError("이 가짜는 == 조건만 지원합니다.")
        if isinstance(filter.value, str) and len(filter.value.encode("utf-8")) >= 1500:
            # 진짜 Firestore: InvalidArgument 400 "value for <field> is too large to be used in a query"
            # 정확히 1500바이트인 값도 거부되는 것을 확인했다(한계는 그보다 조금 낮은 것으로 보인다).
            raise FakeFirestoreError(f"value for {filter.field_path} is too large to be used in a query")
        return self._clone(filters=self._filters + (filter,))

    def order_by(self, field_path: str, direction: str = "ASCENDING") -> "FakeQuery":
        if direction not in ("ASCENDING", "DESCENDING"):
            raise FakeFirestoreError(f"direction이 잘못되었습니다: {direction!r}")
        return self._clone(orders=self._orders + ((field_path, direction),))

    def limit(self, count: int) -> "FakeQuery":
        if not isinstance(count, int) or count <= 0:
            raise FakeFirestoreError("limit은 1 이상의 정수여야 합니다.")
        return self._clone(limit=count)

    def stream(self):
        if self._filters and self._orders:
            raise FakeFirestoreError(
                "where와 order_by를 함께 쓰면 진짜 Firestore는 복합 색인이 필요합니다. "
                "조건이 있으면 order_by 없이 가져와 파이썬에서 정렬하세요."
            )
        docs = self._db._data.get(self._collection, {})
        rows = [
            (doc_id, data)
            for doc_id, data in docs.items()
            if all(data.get(f.field_path, _MISSING) == f.value and f.field_path in data for f in self._filters)
        ]
        rows.sort(key=lambda r: r[0])  # 기본 순서: 문서 ID
        for field, direction in reversed(self._orders):
            rows = [r for r in rows if field in r[1]]  # 필드가 없는 문서는 order_by 결과에서 빠진다
            rows.sort(key=lambda r: r[1][field], reverse=(direction == "DESCENDING"))
        if self._limit is not None:
            rows = rows[: self._limit]
        ref_for = lambda doc_id: FakeDocumentReference(self._db, self._collection, doc_id)  # noqa: E731
        return iter([FakeSnapshot(ref_for(doc_id), copy.deepcopy(data)) for doc_id, data in rows])


_MISSING = object()


class FakeCollection(FakeQuery):
    def __init__(self, db: "FakeFirestore", name: str):
        super().__init__(db, name)

    def document(self, doc_id: str | None = None) -> FakeDocumentReference:
        if doc_id is None:
            doc_id = uuid.uuid4().hex[:20]  # 진짜도 None이면 자동 ID
        # 진짜 SDK: 문서 ID에 '/'가 들어 있으면 경로로 해석한다. 'a/b'는 ValueError(문서 경로는 짝수 구간),
        # 'a/b/c'는 cases/a/b/c, 즉 하위 컬렉션의 다른 문서를 가리킨다. 빈 ID도 오류다.
        if not isinstance(doc_id, str) or doc_id == "" or "/" in doc_id:
            raise FakeFirestoreError(f"문서 ID가 올바르지 않습니다(빈 값이거나 '/' 포함): {doc_id!r}")
        return FakeDocumentReference(self._db, self._collection, doc_id)


class _Writes:
    """batch·transaction이 공유하는 '모아 두었다가 한 번에 반영' 동작."""

    def __init__(self):
        self._ops: list = []

    def set(self, ref: FakeDocumentReference, data: dict) -> None:
        _check_storable(data)
        self._ops.append(("set", ref, copy.deepcopy(data)))

    def update(self, ref: FakeDocumentReference, changes: dict) -> None:
        _check_storable(changes)
        self._ops.append(("update", ref, dict(changes)))

    def delete(self, ref: FakeDocumentReference) -> None:
        self._ops.append(("delete", ref, None))

    def _apply(self) -> None:
        ops, self._ops = self._ops, []
        for kind, ref, data in ops:
            if kind == "delete":
                ref.delete()
            else:
                getattr(ref, kind)(data)


class FakeBatch(_Writes):
    def commit(self) -> None:
        self._apply()


class FakeTransaction(_Writes):
    pass


class FakeFirestore:
    """진짜 `firestore.Client` 대신 쓰는 메모리 DB."""

    def __init__(self):
        self._data: dict[str, dict[str, dict]] = {}

    def collection(self, name: str) -> FakeCollection:
        return FakeCollection(self, name)

    def batch(self) -> FakeBatch:
        return FakeBatch()

    def transaction(self) -> FakeTransaction:
        return FakeTransaction()

    # 테스트가 저장된 원본을 확인할 때 쓴다.
    def raw(self, collection: str) -> dict[str, dict]:
        return copy.deepcopy(self._data.get(collection, {}))


def _transactional(fn):
    """`firestore.transactional` 흉내: 끝까지 성공해야 쓰기를 반영하고, 예외가 나면 버린다."""

    def wrapper(transaction: FakeTransaction, *args, **kwargs):
        try:
            result = fn(transaction, *args, **kwargs)
        except BaseException:
            transaction._ops.clear()
            raise
        transaction._apply()
        return result

    return wrapper


FAKE_SDK = SimpleNamespace(FieldFilter=FakeFieldFilter, transactional=_transactional)
