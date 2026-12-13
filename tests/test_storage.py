"""app.services.storage 테스트. 저장 루트는 pytest 임시 폴더(tmp_path)를 쓴다."""

import errno
import hashlib
import os

import pytest

from app.services.storage import (
    GIB,
    MB,
    FileAlreadyExistsError,
    FileStorage,
    FileTooLargeError,
    StorageConfigError,
    StorageError,
    StorageFullError,
    StorageIOError,
    StoragePathError,
    StoredFileNotFoundError,
    original_path,
    result_path,
)

DATA = b"DICM-test-bytes" * 10


@pytest.fixture
def storage(tmp_path):
    return FileStorage(tmp_path / "uploads")


# ---------------------------------------------------------------- 경로 규칙


def test_원본과_결과는_다른_경로다():
    assert original_path("c1", "i1") == "c1/i1/original.dcm"
    assert result_path("c1", "i1", "median_k3.png") == "c1/i1/results/median_k3.png"


@pytest.mark.parametrize("bad", ["", "..", ".", "a/b", "a\\b", "C:", "a*b", None, 5])
def test_경로에_쓸_수_없는_ID는_거부(bad):
    with pytest.raises(StoragePathError):
        original_path(bad, "i1")
    with pytest.raises(StoragePathError):
        original_path("c1", bad)
    with pytest.raises(StoragePathError):
        result_path("c1", "i1", bad)


# ---------------------------------------------------------------- 저장 → 읽기


def test_저장하고_다시_읽으면_해시가_같다(storage):
    saved = storage.save("c1/i1/original.dcm", DATA)
    assert saved.rel_path == "c1/i1/original.dcm"  # DB에는 상대 경로만
    assert saved.size_bytes == len(DATA)
    assert saved.sha256 == hashlib.sha256(DATA).hexdigest()

    loaded = storage.read(saved.rel_path, expected_sha256=saved.sha256)
    assert loaded.data == DATA
    assert loaded.sha256 == saved.sha256
    assert loaded.matches


def test_저장_루트는_처음_저장할_때_만든다(tmp_path):
    root = tmp_path / "새폴더" / "uploads"
    FileStorage(root).save("a/b.dcm", DATA)
    assert (root / "a" / "b.dcm").read_bytes() == DATA


def test_파일이_바뀌면_읽을_때_해시가_다르다고_알려준다(storage):
    saved = storage.save("c1/i1/original.dcm", DATA)
    (storage.root / saved.rel_path).write_bytes(DATA + b"!")  # 누가 디스크에서 파일을 바꿈

    loaded = storage.read(saved.rel_path, expected_sha256=saved.sha256)
    assert not loaded.matches
    assert loaded.sha256 != saved.sha256


def test_비교할_해시가_없으면_matches는_True(storage):
    storage.save("a/b.dcm", DATA)
    assert storage.read("a/b.dcm").matches


def test_없는_파일을_읽으면_전용_오류(storage):
    with pytest.raises(StoredFileNotFoundError):
        storage.read("c1/none/original.dcm")


# ---------------------------------------------------------------- 원본 보존


def test_같은_경로에_다시_저장하면_거부하고_원본은_그대로(storage):
    storage.save("c1/i1/original.dcm", DATA)
    with pytest.raises(FileAlreadyExistsError):
        storage.save("c1/i1/original.dcm", b"other")
    assert storage.read("c1/i1/original.dcm").data == DATA


# ---------------------------------------------------------------- 경로 탈출


@pytest.mark.parametrize(
    "bad",
    ["../x.dcm", "a/../../x.dcm", "/etc/passwd", "C:/x.dcm", "a\\..\\x.dcm", "", "a//b.dcm", "./a.dcm", "a/b/"],
)
def test_루트_밖으로_나가는_경로는_저장_읽기_삭제_모두_거부(storage, tmp_path, bad):
    with pytest.raises(StoragePathError):
        storage.save(bad, DATA)
    with pytest.raises(StoragePathError):
        storage.read(bad)
    with pytest.raises(StoragePathError):
        storage.delete(bad)
    assert not (tmp_path / "x.dcm").exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows는 심볼릭 링크를 만들려면 관리자 권한이 필요하다")
def test_심볼릭_링크로_루트_밖을_가리키면_거부(storage, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    storage.root.mkdir(parents=True)
    (storage.root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(StoragePathError):
        storage.save("link/x.dcm", DATA)
    assert list(outside.iterdir()) == []


# ---------------------------------------------------------------- 크기 상한


def test_한_파일_상한을_넘으면_거부하고_아무것도_남기지_않는다(tmp_path):
    storage = FileStorage(tmp_path / "u", max_file_bytes=10)
    storage.save("a/ok.dcm", b"0123456789")  # 딱 상한까지는 된다
    with pytest.raises(FileTooLargeError):
        storage.save("a/big.dcm", b"0123456789!")
    assert not storage.exists("a/big.dcm")


def test_전체_용량_상한을_넘으면_거부(tmp_path):
    storage = FileStorage(tmp_path / "u", max_total_bytes=25)
    storage.save("a/1.dcm", b"x" * 10)
    storage.save("a/2.dcm", b"x" * 10)
    assert storage.used_bytes() == 20
    with pytest.raises(StorageFullError):
        storage.save("a/3.dcm", b"x" * 10)
    assert not storage.exists("a/3.dcm")


# ---------------------------------------------------------------- 삭제


def test_삭제하면_비게_된_폴더도_지우고_루트는_남긴다(storage):
    storage.save("c1/i1/original.dcm", DATA)
    storage.save("c1/i2/original.dcm", DATA)
    assert storage.delete("c1/i1/original.dcm") is True
    assert not (storage.root / "c1" / "i1").exists()
    assert (storage.root / "c1" / "i2" / "original.dcm").exists()  # 다른 영상은 그대로
    assert storage.delete("c1/i1/original.dcm") is False  # 이미 없음
    assert storage.delete("c1/i2/original.dcm") is True
    assert storage.root.exists() and list(storage.root.iterdir()) == []


# ---------------------------------------------------------------- 설정


def test_설정이_없으면_기본값():
    s = FileStorage.from_settings(None)
    assert str(s.root).replace("\\", "/") == "data/uploads"
    assert s.max_file_bytes == 5 * MB
    assert s.max_total_bytes == 1 * GIB


def test_설정값을_읽는다(tmp_path):
    s = FileStorage.from_settings({"root_dir": str(tmp_path), "max_file_mb": 1.5, "max_total_gb": 2})
    assert s.root == tmp_path
    assert s.max_file_bytes == int(1.5 * MB)
    assert s.max_total_bytes == 2 * GIB


def test_홈_폴더_표시를_펼친다():
    s = FileStorage.from_settings({"root_dir": "~/pacs-data/uploads"})
    assert "~" not in str(s.root)


@pytest.mark.parametrize(
    "settings",
    [
        {"root_dir": ""},
        {"root_dir": 5},
        {"max_file_mb": 0},
        {"max_file_mb": -1},
        {"max_file_mb": "20"},
        {"max_total_gb": True},
        {"max_total_gb": float("nan")},
        {"max_total_gb": float("inf")},
    ],
)
def test_잘못된_설정은_거부(settings):
    with pytest.raises(StorageConfigError):
        FileStorage.from_settings(settings)


def test_bytes가_아니면_거부(storage):
    with pytest.raises(TypeError):
        storage.save("a/b.dcm", "문자열")


# ---------------------------------------------------------------- 디스크 오류 → StorageError (화면에 traceback 대신 안내)


@pytest.fixture
def broken_root(tmp_path):
    """저장 루트를 일반 파일 아래로 잘못 지정한 경우(서버 설정 실수)."""
    (tmp_path / "afile").write_text("not a folder")
    return FileStorage(tmp_path / "afile" / "uploads")


def test_저장_루트가_폴더가_아니면_저장이_안내문_오류로_바뀐다(broken_root):
    with pytest.raises(StorageIOError, match="root_dir") as info:
        broken_root.save("c1/i1/original.dcm", DATA)
    assert isinstance(info.value.__cause__, OSError)  # 원래 오류는 원인으로 남는다


def test_저장_루트가_폴더가_아니면_읽기_삭제_확인도_StorageError(broken_root):
    # 운영체제마다 '파일 없음' 또는 '폴더 아님'으로 다르게 나오지만, 어느 쪽이든 StorageError다.
    with pytest.raises(StorageError):
        broken_root.read("c1/i1/original.dcm")
    try:
        assert broken_root.delete("c1/i1/original.dcm") is False
    except StorageError:
        pass
    try:
        assert broken_root.exists("c1/i1/original.dcm") is False
    except StorageError:
        pass


def test_디스크가_가득_차면_안내문_오류이고_반쯤_쓴_파일을_남기지_않는다(storage, monkeypatch):
    def disk_full(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", disk_full)
    with pytest.raises(StorageIOError, match="디스크 공간"):
        storage.save("c1/i1/original.dcm", DATA)
    monkeypatch.undo()
    assert not storage.exists("c1/i1/original.dcm")


def test_파일을_만들_수_없으면_안내문_오류(storage, monkeypatch):
    real_open = open

    def no_permission(path, mode="r", *args, **kwargs):
        if "x" in mode:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", no_permission)
    with pytest.raises(StorageIOError, match="쓰기 권한"):
        storage.save("c1/i1/original.dcm", DATA)


def test_읽기_권한이_없으면_안내문_오류(storage, monkeypatch):
    from pathlib import Path

    storage.save("c1/i1/original.dcm", DATA)

    def no_permission(self):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", no_permission)
    with pytest.raises(StorageIOError, match="읽지"):
        storage.read("c1/i1/original.dcm")


# ---------------------------------------------------------------- 케이스 폴더 삭제


def test_delete_case_dir는_케이스_폴더의_파일을_모두_지운다(storage):
    storage.save(original_path("case1", "img1"), b"a")
    storage.save(result_path("case1", "img1", "r.png"), b"b")
    storage.save(original_path("case1", "img2"), b"c")
    storage.save(original_path("case2", "img9"), b"d")  # 다른 케이스
    assert storage.delete_case_dir("case1") == 3
    assert not (storage.root / "case1").exists()
    assert storage.exists(original_path("case2", "img9"))
    assert storage.root.is_dir()  # 저장 루트는 남는다


def test_delete_case_dir_폴더가_없으면_0(storage):
    assert storage.delete_case_dir("nothing") == 0


@pytest.mark.parametrize("bad", ["", "..", "a/b", "../x", "a\\b", "C:"])
def test_delete_case_dir는_케이스_ID가_아니면_거부한다(storage, bad):
    storage.save(original_path("case1", "img1"), b"a")
    with pytest.raises(StoragePathError):
        storage.delete_case_dir(bad)
    assert storage.exists(original_path("case1", "img1"))
