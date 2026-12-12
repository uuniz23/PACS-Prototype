"""케이스를 검토자에게 배정하는 임시 스크립트 (앱 밖에서, 키가 있는 PC·서버에서 실행).

검토 상태 변경 화면(Issue #22)이 들어오기 전까지, 검토자 계정으로 뷰어·AI 추론·측정·리포트를
확인하거나 시연하려면 케이스가 그 검토자에게 배정되어 있어야 한다. 그때만 이 스크립트를 쓴다.
상태 변경 화면이 병합되면 앱에서 배정하고, 이 스크립트는 지운다.

    python scripts/assign_case.py --case-id <케이스 ID> --reviewer reviewer@example.com

design.md 5절 전이표의 "접수 → 배정" 조건을 그대로 검사한다.
- 케이스가 접수 상태여야 한다(이미 배정된 케이스는 바꾸지 않는다).
- 영상이 1장 이상 있어야 한다.
- 배정할 계정의 역할이 검토자여야 한다.
기록은 history에 이벤트 "assign", 실행자 "script:assign_case"로 남는다.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.permissions import REVIEWER  # noqa: E402
from app.services.repo import STATUS_ASSIGNED, STATUS_RECEIVED, CaseRecord, ConflictError, Repo  # noqa: E402

ACTOR = "script:assign_case"
EVENT = "assign"  # Issue #22의 동작 이름과 같다


class AssignError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def assign(repo: Repo, case_id: str, reviewer_uid: str) -> CaseRecord:
    """접수 상태 케이스를 검토자에게 배정한다. 조건이 맞지 않으면 AssignError."""
    case = repo.get_case(case_id)
    if case is None:
        raise AssignError(f"케이스를 찾을 수 없습니다: {case_id}")
    if case.status != STATUS_RECEIVED:
        raise AssignError(f"접수 상태인 케이스만 배정할 수 있습니다. (지금 상태: {case.status})")
    if not repo.list_images(case.case_id):
        raise AssignError("영상이 없는 케이스는 배정할 수 없습니다. 영상을 먼저 올려 주세요.")
    user = repo.get_user(reviewer_uid)
    if user is None or user.role != REVIEWER:
        raise AssignError("검토자 역할인 계정에만 배정할 수 있습니다.")
    try:
        return repo.change_status(
            case.case_id,
            to_status=STATUS_ASSIGNED,
            actor_uid=ACTOR,
            event=EVENT,
            assignee_uid=reviewer_uid,
            expected_status=STATUS_RECEIVED,
        )
    except ConflictError as exc:
        raise AssignError("다른 사용자가 먼저 상태를 바꿨습니다. 다시 확인해 주세요.") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="케이스를 검토자에게 배정 (상태 변경 화면이 생기기 전 임시)")
    parser.add_argument("--case-id", required=True, help="배정할 케이스 ID (케이스 목록 화면에서 복사)")
    parser.add_argument("--reviewer", required=True, help="배정할 검토자 계정의 이메일")
    args = parser.parse_args()

    from app.services.firebase_client import RepoConfigError, build_repo
    from app.services.user_admin import UserAdminError, lookup_uid_by_email

    secrets_path = ROOT / ".streamlit" / "secrets.toml"
    if not secrets_path.exists():
        print(f"키 파일이 없습니다: {secrets_path}")
        return 1
    with secrets_path.open("rb") as f:
        service_account = tomllib.load(f).get("firebase_service_account")
    if not service_account:
        print("secrets.toml에 [firebase_service_account]가 없습니다.")
        return 1

    try:
        repo = build_repo(service_account)
        case = assign(repo, args.case_id, lookup_uid_by_email(args.reviewer))
    except (RepoConfigError, UserAdminError, AssignError) as err:
        print(err.message)
        return 1
    print(f"케이스 {case.case_id} → {args.reviewer} 배정 완료 (상태: 배정)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
