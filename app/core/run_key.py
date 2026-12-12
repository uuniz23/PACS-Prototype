"""영상 처리 실행의 run_key와 결과 파일 이름. 순수 함수만 둔다.

run_key 규칙
    같은 영상을 같은 알고리즘·버전·파라미터·ROI로 처리하면 항상 같은 키, 하나라도 다르면 다른 키가 된다.
    아래 값을 JSON(키 정렬, 공백 없음)으로 직렬화해 sha256(소문자 16진수 64자)으로 만든다.

        {"image_id", "algorithm", "version", "params", "roi"}

    - params에는 windowing 값(level, width)도 들어 있다. windowing이 다르면 입력 영상이 달라지기 때문이다.
    - 정수와 같은 실수(3.0)는 정수(3)로 맞춘다. 3과 3.0이 다른 키가 되지 않게 한다.
    - roi가 없으면 null이다.
결과 파일은 `<run_key>.png`다(design.md 4절).
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


class RunKeyError(ValueError):
    """run_key를 만들 수 없는 값(NaN, 지원하지 않는 형식 등)."""


def _canonical(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise RunKeyError(f"NaN·무한대는 쓸 수 없습니다: {value!r}")
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {str(k): _canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    if hasattr(value, "item"):  # numpy 숫자
        return _canonical(value.item())
    raise RunKeyError(f"지원하지 않는 값입니다: {value!r}")


def make_run_key(
    image_id: str,
    algorithm: str,
    version: str,
    params: dict[str, Any],
    roi: dict[str, Any] | None = None,
) -> str:
    """처리 조건으로 run_key(sha256 hex 64자)를 만든다."""
    for name, v in (("image_id", image_id), ("algorithm", algorithm), ("version", version)):
        if not isinstance(v, str) or not v:
            raise RunKeyError(f"{name}은(는) 비어 있지 않은 문자열이어야 합니다.")
    payload = {
        "image_id": image_id,
        "algorithm": algorithm,
        "version": version,
        "params": _canonical(dict(params)),
        "roi": None if roi is None else _canonical(dict(roi)),
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def result_file_name(run_key: str) -> str:
    return f"{run_key}.png"
