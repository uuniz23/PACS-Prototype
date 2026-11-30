"""InMemoryRepo에만 해당하는 테스트. (모든 구현 공통 규칙은 test_repo_contract.py)"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services.repo import Repo
from tests.fakes.memory_repo import InMemoryRepo

ROOT = Path(__file__).resolve().parents[1]


def test_서로_다른_인스턴스는_데이터를_공유하지_않는다():
    a, b = InMemoryRepo(), InMemoryRepo()
    c = a.create_case(exam_type="t", registrant_uid="u")
    assert b.get_case(c.case_id) is None
    assert b.list_cases() == []


def test_시계를_주입하면_만든_시각이_그_값이다():
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ticks = iter(t0 + timedelta(seconds=n) for n in range(100))
    repo = InMemoryRepo(clock=lambda: next(ticks))
    a = repo.create_case(exam_type="t", registrant_uid="u")
    assert a.created_at == t0


def test_시각이_같아도_만든_순서로_정렬된다():
    same = datetime(2026, 1, 1, tzinfo=timezone.utc)
    repo = InMemoryRepo(clock=lambda: same)
    a = repo.create_case(exam_type="t", registrant_uid="u")
    b = repo.create_case(exam_type="t", registrant_uid="u")
    assert [c.case_id for c in repo.list_cases()] == [b.case_id, a.case_id]


def test_InMemoryRepo는_Repo_약속을_만족한다():
    assert isinstance(InMemoryRepo(), Repo)


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_repo_py와_가짜는_firebase_streamlit을_import하지_않는다():
    # 키·패키지가 없는 CI에서도 import되어야 한다.
    for rel in ("app/services/repo.py", "tests/fakes/memory_repo.py"):
        assert not ({"firebase_admin", "google", "streamlit"} & _imports(ROOT / rel)), rel


def test_앱_코드는_tests_가짜를_import하지_않는다():
    for path in (ROOT / "app").rglob("*.py"):
        assert "tests" not in _imports(path), path
