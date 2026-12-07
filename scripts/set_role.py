"""처음 관리자를 지정할 때 쓰는 스크립트 (앱 밖에서, 키가 있는 PC에서 실행).

앱의 역할 관리 화면은 관리자만 쓸 수 있으므로, 맨 처음 관리자 한 명은 이 스크립트로 지정한다.
그 뒤의 역할 지정·변경은 앱의 "👤 사용자" 화면에서 한다.

    python scripts/set_role.py --email admin@example.com --role admin

- `.streamlit/secrets.toml`의 [firebase_service_account] 키를 읽는다.
- 이메일로 Firebase Authentication의 계정을 찾으므로, 계정이 콘솔에 먼저 만들어져 있어야 한다.
- 바꾼 기록은 role_history에 실행자 "script:set_role"로 남는다.
- 마지막 관리자의 역할을 바꾸는 것은 앱과 똑같이 거부한다.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.firebase_client import RepoConfigError, build_repo  # noqa: E402
from app.services.permissions import ADMIN, ROLE_LABELS  # noqa: E402
from app.services.user_admin import UserAdminError, ensure_not_last_admin, lookup_uid_by_email  # noqa: E402

ACTOR = "script:set_role"


def main() -> int:
    parser = argparse.ArgumentParser(description="사용자 역할 지정 (처음 관리자 지정용)")
    parser.add_argument("--email", required=True, help="역할을 지정할 계정의 이메일")
    parser.add_argument("--role", required=True, choices=list(ROLE_LABELS), help="admin / reviewer / uploader")
    args = parser.parse_args()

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
        repo = build_repo(service_account)  # Firebase 앱도 여기서 초기화된다
        uid = lookup_uid_by_email(args.email)
        current = repo.get_user(uid)
        if current is not None and current.role == ADMIN and args.role != ADMIN:
            ensure_not_last_admin(repo, uid)
        saved = repo.set_user_role(uid, email=args.email, role=args.role, actor_uid=ACTOR)
    except (RepoConfigError, UserAdminError) as err:
        print(err.message)
        return 1

    print(f"{saved.email} ({saved.uid}) → {ROLE_LABELS[saved.role]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
