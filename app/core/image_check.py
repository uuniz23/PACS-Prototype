"""등록 영상 자동 점검 (특화 기능 2).

업로드할 때 DICOM 정보로 "검토 전에 사람이 확인해야 할 문제"를 찾는다. 등록은 막지 않고 점검 결과를 남긴다.
(실제 PACS의 등록 단계 품질 점검처럼, 잘못 들어온 영상을 검토 전에 걸러 내기 위한 표시다.)

점검 항목 (코드 → 화면 문장은 `describe`):
- view_mismatch : 검사 구분(PA/AP)과 DICOM 촬영 방향(ViewPosition)이 다르다. AP와 PA는 심장 크기 등이 달라 보인다.
- view_missing  : DICOM에 촬영 방향 정보가 없어 검사 구분을 확인할 수 없다.
- not_chest     : 촬영 부위(BodyPartExamined)가 흉부(CHEST)가 아니다.
- not_xray      : 모달리티가 일반 X-ray(CR, DX)가 아니다.
- no_spacing    : PixelSpacing이 없어 측정을 mm가 아닌 픽셀로만 할 수 있다.
- duplicate     : 같은 파일(sha256)이 이미 등록되어 있다. (DB를 봐야 하므로 서비스가 붙인다)

이 파일은 streamlit, firebase_admin을 import하지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.core.dicom import DicomMeta

VIEW_MISMATCH = "view_mismatch"
VIEW_MISSING = "view_missing"
NOT_CHEST = "not_chest"
NOT_XRAY = "not_xray"
NO_SPACING = "no_spacing"
DUPLICATE = "duplicate"
CHECK_CODES = (VIEW_MISMATCH, VIEW_MISSING, NOT_CHEST, NOT_XRAY, NO_SPACING, DUPLICATE)

# 검사 구분(cases.EXAM_TYPES) → 기대하는 DICOM ViewPosition
EXPECTED_VIEW = {"chest_xray_pa": "PA", "chest_xray_ap": "AP"}
XRAY_MODALITIES = ("CR", "DX")
CHEST = "CHEST"

_MESSAGES = {
    VIEW_MISMATCH: "검사 구분({expected})과 DICOM 촬영 방향({actual})이 다릅니다. AP와 PA는 심장 크기 등이 달라 보이므로 "
    "검사 구분을 확인해 주세요.",
    VIEW_MISSING: "DICOM에 촬영 방향(ViewPosition) 정보가 없어 검사 구분({expected})이 맞는지 확인할 수 없습니다.",
    NOT_CHEST: "촬영 부위가 흉부(CHEST)가 아닙니다: {actual}.",
    NOT_XRAY: "모달리티가 일반 X-ray(CR, DX)가 아닙니다: {actual}.",
    NO_SPACING: "PixelSpacing이 없어 측정을 mm가 아닌 픽셀 단위로만 할 수 있습니다.",
    DUPLICATE: "같은 파일이 이미 등록되어 있습니다(중복 등록).",
}


def _norm(value: str | None) -> str:
    return (value or "").strip().upper()


def check_dicom(meta: DicomMeta, exam_type: str) -> list[str]:
    """DICOM 정보만으로 할 수 있는 점검. 문제가 있는 항목의 코드를 CHECK_CODES 순서로 돌려준다(없으면 빈 목록)."""
    codes: list[str] = []
    expected = EXPECTED_VIEW.get(exam_type)
    view = _norm(meta.view_position)
    if expected:
        if not view:
            codes.append(VIEW_MISSING)
        elif view != expected:
            codes.append(VIEW_MISMATCH)
    body = _norm(meta.body_part)
    if body and body != CHEST:  # 부위 정보가 없는 파일은 많아서 없음은 문제로 보지 않는다
        codes.append(NOT_CHEST)
    modality = _norm(meta.modality)
    if modality and modality not in XRAY_MODALITIES:
        codes.append(NOT_XRAY)
    if meta.pixel_spacing is None:
        codes.append(NO_SPACING)
    return codes


def ordered(codes: Iterable[str]) -> list[str]:
    """알려진 코드만, 정해진 순서로, 중복 없이."""
    have = set(codes)
    return [c for c in CHECK_CODES if c in have]


def describe(code: str, meta: DicomMeta | None = None, exam_type: str | None = None) -> str:
    """점검 코드를 화면 문장으로. meta·exam_type이 있으면 실제 값을 넣는다."""
    template = _MESSAGES.get(code)
    if template is None:
        return f"알 수 없는 점검 항목: {code}"
    expected = EXPECTED_VIEW.get(exam_type or "", "PA/AP")
    actual = "-"
    if meta is not None:
        actual = {
            VIEW_MISMATCH: meta.view_position,
            NOT_CHEST: meta.body_part,
            NOT_XRAY: meta.modality,
        }.get(code) or "-"
    return template.format(expected=expected, actual=actual)
