"""firebase_client: 설정 오류 처리와 Repo 하나만 만들기. (진짜 Firebase에 연결하지 않는다)"""

from __future__ import annotations

import pytest

from app.services import firebase_client
from app.services.firebase_client import RepoConfigError, build_firestore_client, get_repo, reset_repo
from app.services.firestore_repo import FirestoreRepo
from tests.fakes.fake_firestore import FakeFirestore

GOOD = {
    "type": "service_account",
    "project_id": "demo",
    "private_key": "-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\n",
    "client_email": "x@demo.iam.gserviceaccount.com",
}


@pytest.fixture(autouse=True)
def _fresh():
    reset_repo()
    yield
    reset_repo()


@pytest.mark.parametrize("missing", ["type", "project_id", "private_key", "client_email"])
def test_필수_키가_비면_RepoConfigError(missing):
    bad = {**GOOD, missing: ""}
    with pytest.raises(RepoConfigError) as exc:
        build_firestore_client(bad)
    assert missing in exc.value.message


def test_키_섹션이_없으면_RepoConfigError():
    with pytest.raises(RepoConfigError):
        get_repo(secrets={"firebase": {"api_key": "x"}})


def test_가짜_키는_RepoConfigError로_끝난다():
    # SDK가 없으면 '패키지 없음', 있으면 '키 형식 오류'. 어느 쪽이든 같은 예외여야 한다.
    with pytest.raises(RepoConfigError):
        build_firestore_client(GOOD)


def test_get_repo는_한_번만_만들고_같은_것을_돌려준다(monkeypatch):
    built = []

    def fake_build(service_account, *, prefix=""):
        built.append(service_account)
        return FirestoreRepo(FakeFirestore())

    monkeypatch.setattr(firebase_client, "build_repo", fake_build)
    secrets = {"firebase_service_account": GOOD}
    first = get_repo(secrets)
    assert get_repo(secrets) is first
    assert len(built) == 1


def test_설정_오류는_저장하지_않아_고치면_다음에_성공한다(monkeypatch):
    with pytest.raises(RepoConfigError):
        get_repo(secrets={})
    monkeypatch.setattr(firebase_client, "build_repo", lambda sa, *, prefix="": FirestoreRepo(FakeFirestore()))
    assert get_repo(secrets={"firebase_service_account": GOOD}) is not None
