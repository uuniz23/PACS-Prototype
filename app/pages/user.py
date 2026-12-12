"""사용자 화면: 내 계정 정보와 역할, 관리자의 역할 관리."""

import streamlit as st

from app.components.session import get_actor, set_current_role
from app.core.case_filter import KST
from app.services.firebase_client import get_repo_or_stop
from app.services.permissions import ROLE_LABELS, USER_MANAGE, PermissionDenied, can
from app.services.user_admin import RoleChangedError, UserAdminError, change_role

_REPO_ERROR = "저장소에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요."


def render_user_page() -> None:
    st.title("사용자", anchor=False)

    actor = get_actor()
    if actor is None:
        st.warning("로그인 정보가 없습니다.")
        return

    with st.container(border=True):
        st.markdown("### 계정 정보")
        st.write(f"**이메일**: {actor['email']}")
        st.write(f"**역할**: {ROLE_LABELS.get(actor['role'], '지정되지 않음')}")
        st.caption("역할이 바뀌면 다음 로그인부터 반영됩니다.")

    if can(actor, USER_MANAGE):
        _render_role_admin(actor)


def _render_role_admin(actor: dict) -> None:
    st.markdown("### 역할 관리")
    repo = get_repo_or_stop()
    role_options = list(ROLE_LABELS)

    with st.form("role_form", clear_on_submit=True):
        email = st.text_input("사용자 이메일", placeholder="name@example.com")
        role = st.selectbox("역할", role_options, format_func=lambda r: ROLE_LABELS[r])
        submitted = st.form_submit_button("역할 지정", type="primary")

    if submitted:
        try:
            saved = change_role(repo, actor, email=email, role=role)
        except RoleChangedError as err:
            # 로그인 중에 역할이 바뀌었다: 세션도 저장소 값으로 고치고, 관리 화면은 더 보여 주지 않는다.
            set_current_role(err.current_role)
            st.warning(err.message)
            return
        except (PermissionDenied, UserAdminError) as err:
            st.error(err.message)
        except Exception:  # Firestore 연결 오류 등: traceback 대신 안내문
            st.error(_REPO_ERROR)
        else:
            st.success(f"{saved.email}의 역할을 {ROLE_LABELS[saved.role]}(으)로 지정했습니다. 다음 로그인부터 반영됩니다.")

    st.markdown("#### 사용자 목록")
    try:
        users = repo.list_users()
        changes = repo.list_role_history(limit=20)
    except Exception:  # Firestore 연결 오류 등
        st.error(_REPO_ERROR)
        return
    if users:
        st.dataframe(
            [
                {"이메일": u.email, "역할": ROLE_LABELS.get(u.role, u.role), "등록일": u.created_at.astimezone(KST).strftime("%Y-%m-%d")}
                for u in users
            ],
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("역할이 지정된 사용자가 없습니다.")

    st.markdown("#### 최근 역할 변경 기록")
    if changes:
        emails = {u.uid: u.email for u in users}
        st.dataframe(
            [
                {
                    "시간": c.created_at.astimezone(KST).strftime("%Y-%m-%d %H:%M"),
                    "대상": c.email,
                    "이전 역할": ROLE_LABELS.get(c.from_role, "없음"),
                    "바뀐 역할": ROLE_LABELS.get(c.to_role, c.to_role),
                    "바꾼 사람": emails.get(c.actor_uid, c.actor_uid),
                }
                for c in changes
            ],
            hide_index=True,
            use_container_width=True,
        )
        st.caption("시간과 등록일은 한국 시간(KST) 기준입니다.")
    else:
        st.info("역할 변경 기록이 없습니다.")
