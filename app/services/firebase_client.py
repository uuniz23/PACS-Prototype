"""Firebase Admin SDK 초기화와 `Repo` 얻기.

화면(pages)과 서비스는 이 파일의 `get_repo()`로 Repo를 받는다. Firestore를 직접 만지지 않는다.

    repo = get_repo_or_stop()      # 화면에서: 키가 없으면 안내문을 띄우고 멈춘다
    repo = get_repo()              # 서비스에서: 키가 없으면 RepoConfigError

키(서비스 계정)는 `.streamlit/secrets.toml`의 `[firebase_service_account]`에서 읽는다.
키가 없다고 가짜 저장소(InMemoryRepo)로 대신 돌지 않는다. 데이터가 사라지는 줄 모르고
쓰는 사고를 막기 위해서다.

`firebase_admin`, `streamlit`은 함수 안에서 불러온다. 그래서 이 파일은 둘 다 없는
환경(pytest, GitHub Actions)에서도 import된다.

Streamlit은 화면이 바뀔 때마다 스크립트를 다시 실행한다. `get_repo()`는 프로세스에서
한 번만 만들고 이후에는 같은 것을 돌려준다(Firebase 앱을 두 번 초기화하면 오류가 나기 때문).
"""

from __future__ import annotations

import threading
from typing import Any, Mapping

from app.services.firestore_repo import FirestoreRepo
from app.services.repo import Repo

SECRETS_SECTION = "firebase_service_account"
REQUIRED_KEYS = ("type", "project_id", "private_key", "client_email")


class RepoConfigError(Exception):
    """저장소를 쓸 준비가 안 됐다(키 없음, 키 형식 오류, 패키지 미설치). 설정 문제다."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


_lock = threading.Lock()
_repo: Repo | None = None


def build_firestore_client(service_account: Mapping[str, Any]):
    """서비스 계정 값으로 Firestore 클라이언트를 만든다. 여러 번 불러도 안전하다."""
    missing = [key for key in REQUIRED_KEYS if not service_account.get(key)]
    if missing:
        raise RepoConfigError(
            f"Firebase 서비스 계정 키가 비어 있습니다: {', '.join(missing)}. "
            ".streamlit/secrets.toml의 [firebase_service_account]를 확인해 주세요."
        )
    try:
        import firebase_admin
        from firebase_admin import credentials, firestore
    except ImportError as exc:
        raise RepoConfigError(
            "firebase-admin 패키지가 설치되어 있지 않습니다. `pip install -r requirements.txt`를 실행해 주세요."
        ) from exc

    try:
        app = firebase_admin.get_app()  # 이미 초기화되어 있으면 그것을 쓴다
    except ValueError:
        try:
            app = firebase_admin.initialize_app(credentials.Certificate(dict(service_account)))
        except ValueError as exc:  # 키 형식이 잘못됨
            raise RepoConfigError(
                "Firebase 서비스 계정 키 형식이 올바르지 않습니다. "
                "팀장에게 받은 값을 .streamlit/secrets.toml에 그대로 붙였는지 확인해 주세요."
            ) from exc
    return firestore.client(app)


def build_repo(service_account: Mapping[str, Any], *, prefix: str = "") -> FirestoreRepo:
    return FirestoreRepo(build_firestore_client(service_account), prefix=prefix)


def _read_service_account(secrets: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if secrets is None:
        import streamlit as st

        secrets = st.secrets
    try:
        return secrets[SECRETS_SECTION]
    except (KeyError, FileNotFoundError) as exc:
        raise RepoConfigError(
            "Firebase 키가 설정되지 않았습니다. 팀장에게 받은 값을 .streamlit/secrets.toml에 넣어 주세요."
        ) from exc


def get_repo(secrets: Mapping[str, Any] | None = None) -> Repo:
    """프로세스에서 하나뿐인 Repo. 처음 부를 때 만든다.

    `secrets`는 테스트용이다. 생략하면 st.secrets에서 읽는다.
    설정 오류는 `RepoConfigError`로 나오고, 실패한 결과는 저장하지 않는다(고치면 다음 실행에서 성공).
    """
    global _repo
    with _lock:
        if _repo is None:
            _repo = build_repo(_read_service_account(secrets))
        return _repo


def reset_repo() -> None:
    """저장된 Repo를 버린다. 테스트용."""
    global _repo
    with _lock:
        _repo = None


def get_repo_or_stop() -> Repo:
    """화면용. 설정이 안 되어 있으면 안내문을 보여 주고 이 화면의 실행을 멈춘다."""
    import streamlit as st

    try:
        return get_repo()
    except RepoConfigError as exc:
        st.error(exc.message)
        st.stop()
        raise  # st.stop()이 예외를 내므로 여기에 오지 않는다(타입 검사용)
