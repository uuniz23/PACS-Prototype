"""메모 판 묶기(app/core/notes.py) 테스트."""

from dataclasses import dataclass

from app.core.notes import build_threads, filter_threads


@dataclass
class N:
    note_id: str
    kind: str = "memo"
    replaces_note_id: str | None = None


def test_수정하지_않은_메모는_판이_하나다():
    (t,) = build_threads([N("a")])
    assert t.latest.note_id == "a" and t.previous == () and not t.edited


def test_새_판을_추가하면_최신_판과_이전_판이_모두_나온다():
    (t,) = build_threads([N("a"), N("b", replaces_note_id="a"), N("c", replaces_note_id="b")])
    assert t.latest.note_id == "c"
    assert [n.note_id for n in t.previous] == ["a", "b"]
    assert t.edited


def test_묶음은_처음_쓴_시간순이다():
    threads = build_threads([N("a"), N("b"), N("a2", replaces_note_id="a")])
    assert [t.latest.note_id for t in threads] == ["a2", "b"]


def test_이전_판이_목록에_없으면_그_글이_처음_판이다():
    (t,) = build_threads([N("b", replaces_note_id="missing")])
    assert t.latest.note_id == "b" and not t.edited


def test_같은_글을_두_번_대신하면_갈래를_따로_둔다():
    threads = build_threads([N("a"), N("b", replaces_note_id="a"), N("c", replaces_note_id="a")])
    assert [t.latest.note_id for t in threads] == ["b", "c"]


def test_종류로_거른다():
    threads = build_threads([N("a"), N("r", kind="report"), N("s", kind="resubmit")])
    assert [t.latest.note_id for t in filter_threads(threads, ("memo", "resubmit"))] == ["a", "s"]
