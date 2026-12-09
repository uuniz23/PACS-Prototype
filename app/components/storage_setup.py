"""화면에서 파일 저장소(FileStorage)를 얻는다. st.secrets의 [storage]는 여기서만 읽는다.

서비스(`app/services/storage.py`, `images.py`)는 저장 루트를 인자로 받으므로 테스트는 임시 폴더로 한다.
[storage]가 없으면 로컬 기본값(`data/uploads`)을 쓴다. 서버에서는 반드시 저장소 폴더 밖을 지정한다.
"""

from __future__ import annotations

import streamlit as st

from app.services.storage import FileStorage, StorageError


def _storage_settings() -> dict:
    try:
        return dict(st.secrets["storage"])
    except Exception:  # secrets.toml이 없거나 [storage]가 없음 → 기본값
        return {}


def get_storage_or_stop() -> FileStorage:
    """설정이 잘못되어 있으면 안내문을 보여 주고 이 화면의 실행을 멈춘다."""
    try:
        return FileStorage.from_settings(_storage_settings())
    except StorageError as exc:
        st.error(f"{exc.message} .streamlit/secrets.toml의 [storage]를 확인해 주세요.")
        st.stop()
        raise  # st.stop()이 예외를 내므로 여기에 오지 않는다(타입 검사용)
