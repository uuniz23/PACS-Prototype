"""로그인 후 모든 화면에 쓰는 공통 스타일(사이드바 메뉴, 카드, 상단 툴바 정리).

- 색·글꼴·모서리는 .streamlit/config.toml의 [theme], [theme.sidebar]로 정한다(공식 설정).
  여기 CSS는 설정으로 안 되는 부분만 다룬다.
- Streamlit 내부 이름(data-testid)에 기대는 선택자는 버전이 바뀌면 깨질 수 있다. 깨져도 기본 모양으로 돌아갈 뿐
  화면 이동·버튼 같은 동작은 그대로다.
- 상단 줄(header)은 숨기지 않는다. 사이드바를 접었을 때 다시 펴는 버튼이 그 안에 있기 때문이다.
  Deploy 버튼, ⋮ 메뉴, 실행 중 표시만 숨긴다.
- 카드: st.container(border=True, key="card-...")로 만든 상자는 흰 배경이 된다(key가 CSS 클래스 st-key-card-...가 된다).
"""

import base64

from app.components.login_theme import ACCENT


def _svg_uri(path_d: str) -> str:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="1.8" '
        f'stroke-linecap="round" stroke-linejoin="round">{path_d}</svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


# 사이드바 메뉴 아이콘. streamlit_app.py ROUTES의 순서와 같아야 한다(CSS가 n번째 항목에 붙인다).
# 순서가 어긋나도 아이콘만 바뀔 뿐 메뉴 동작은 그대로다.
MENU_ICONS = [
    _svg_uri('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>'),  # 케이스 목록
    _svg_uri('<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M12 8v8M8 12h8"/>'),  # 케이스 등록
    _svg_uri('<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>'),  # 상세·뷰어
    _svg_uri('<path d="M9 11l3 3 8-8"/><path d="M20 12v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9"/>'),  # 검토
    _svg_uri('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),  # 이력
    _svg_uri('<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/>'),  # 사용자
]

LOGO_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2" '
        b'stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/>'
        b'<path d="M12 7v10M7 12h10"/></svg>'
    ).decode("ascii")
)

SHIELD_URI = _svg_uri('<path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6Z"/>')  # 역할 배지 아이콘

SIDEBAR_LOGO_HTML = f"""
<div class="pacs-side-logo">
  <div class="pacs-side-mark"><img src="{LOGO_URI}" alt="" width="22" height="22"></div>
  <div class="pacs-side-name">PACS<span> Prototype</span></div>
</div>
<div class="pacs-side-section">메뉴</div>
"""

_MENU_ICON_CSS = "\n".join(
    f'[data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child({n}) [data-testid="stRadioOption"]::before '
    f'{{ -webkit-mask-image: url("{uri}"); mask-image: url("{uri}"); }}'
    for n, uri in enumerate(MENU_ICONS, 1)
)

APP_CSS = f"""
<style>
/* ---- 상단 줄: Deploy, ⋮ 메뉴, 실행 중 표시, 위쪽 색 띠만 숨긴다 (사이드바 펴기 버튼은 남긴다) */
[data-testid="stAppDeployButton"], [data-testid="stMainMenu"], [data-testid="stStatusWidget"],
[data-testid="stDecoration"] {{ display: none !important; }}
[data-testid="stHeader"] {{ background: transparent; }}

/* ---- 본문 */
[data-testid="stMainBlockContainer"] {{ padding-top: 40px; padding-bottom: 48px; max-width: 1400px; }}
[data-testid="stMain"] h1 {{ font-size: 28px !important; font-weight: 700 !important; letter-spacing: -0.01em; padding-bottom: 2px !important; }}
[class*="st-key-card-"] {{ background: #FFFFFF; border-radius: 12px !important; }}

/* ---- 상세·뷰어: 어두운 도구 막대, 검은 영상 창, 상태 줄 (PACS 판독 화면처럼) */
.pacs-viewer-title {{ font-size: 24px !important; font-weight: 700 !important; padding: 0 !important; margin: 0 0 2px 0 !important; }}
.pacs-viewer-title code {{ font-size: 20px; background: transparent; color: inherit; padding: 0; }}
.st-key-viewer-toolbar {{
  background: #0F1B2D; border: 1px solid #1B2A40; border-bottom: none; border-radius: 12px 12px 0 0;
  padding: 10px 12px; gap: 8px !important;
}}
.st-key-viewer-toolbar p, .st-key-viewer-toolbar label {{ color: #C9D6E6 !important; }}
.st-key-viewer-toolbar [data-testid="stWidgetLabel"] p {{ font-size: 11px; font-weight: 600; letter-spacing: .06em; color: #7F93AD !important; }}
.st-key-viewer-toolbar [data-testid="stBaseButton-secondary"],
.st-key-viewer-toolbar [data-testid="stPopoverButton"] {{ background: #0A1424; border: 1px solid #22344F; color: #C9D6E6; }}
.st-key-viewer-toolbar [data-testid="stPopoverButton"] p {{ color: #C9D6E6 !important; font-size: 13px; }}
.st-key-viewer-toolbar [data-testid="stBaseButton-secondary"]:hover,
.st-key-viewer-toolbar [data-testid="stPopoverButton"]:hover {{ border-color: #5B8DEF; color: #FFFFFF; }}
.st-key-viewer-toolbar [data-testid="stBaseButton-secondary"]:disabled,
.st-key-viewer-toolbar [data-testid="stPopoverButton"]:disabled {{ color: #5A6B82; border-color: #1C2B40; background: #0A1424; }}
.st-key-viewer-toolbar [data-testid="stPopoverButton"]:disabled p {{ color: #5A6B82 !important; }}
.st-key-viewer-toolbar [data-testid="stSelectbox"] [role="group"] {{
  background: #0A1424 !important; border-color: #22344F !important;
}}
.st-key-viewer-toolbar [data-testid="stSelectbox"] input {{ color: #E6EDF7 !important; -webkit-text-fill-color: #E6EDF7; }}
.st-key-viewer-toolbar [data-testid="stSelectbox"] button {{ color: #8FA3BD !important; }}
/* 도구 막대의 라디오를 세그먼트 버튼처럼 */
.st-key-viewer-toolbar [data-testid="stRadioGroup"] {{
  gap: 2px; padding: 3px; background: #0A1424; border: 1px solid #22344F; border-radius: 9px; flex-wrap: wrap;
}}
.st-key-viewer-toolbar [data-testid="stRadioOption"] {{ margin: 0; padding: 4px 12px; border-radius: 6px; min-height: 30px; cursor: pointer; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {{ display: none; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"] > div {{ padding-left: 0; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"] p {{ font-size: 13px; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"]:hover {{ background: #1C2E47; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"]:has(input:checked) {{ background: {ACCENT}; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"]:has(input:checked) p {{ color: #FFFFFF !important; font-weight: 600; }}
.st-key-viewer-filters [data-testid="stRadioOption"]:has(input:checked) {{ background: #E6EDF7; }}
.st-key-viewer-filters [data-testid="stRadioOption"]:has(input:checked) p {{ color: #0C1B2E !important; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"]:has(input:focus-visible) {{ outline: 2px solid #5B8DEF; }}
.st-key-viewer-toolbar [data-testid="stRadioOption"]:has(input:disabled) {{ opacity: .55; cursor: not-allowed; }}
.st-key-viewer-stage {{
  background: #000000; border-left: 1px solid #1B2A40; border-right: 1px solid #1B2A40;
  padding: 10px 0; align-items: center; margin-top: -16px;
}}
.st-key-viewer-stage [data-testid="stImage"], .st-key-viewer-stage iframe {{ margin: 0 auto; }}
.st-key-viewer-stage p {{ color: #C9D6E6; }}
.st-key-viewer-status {{
  background: #0B1524; border: 1px solid #1B2A40; border-top: 1px solid #1E2F47; border-radius: 0 0 12px 12px;
  padding: 10px 16px; margin-top: -16px; gap: 6px !important; min-height: 20px;
}}
.st-key-viewer-status p, .st-key-viewer-status [data-testid="stCaptionContainer"] p {{ color: #C9D6E6 !important; font-size: 13px; }}
.st-key-viewer-status code {{ background: #13233A; color: #E6EDF7; }}
.st-key-viewer-status [data-testid="stBaseButton-secondary"] {{ background: transparent; border-color: #2A4161; color: #CFDBEA; }}
/* 창이 좁으면(사이드바를 펼친 노트북 창 등) 오른쪽 카드 칸이 너무 좁아 글자가 한 자씩 줄바꿈된다.
   이때는 카드들을 영상 아래로 내려 한 줄에 하나씩 놓는다. */
@media (max-width: 1300px) {{
  [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-card-info) {{ flex-wrap: wrap; }}
  [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-card-info) > [data-testid="stColumn"] {{
    flex: 1 1 100% !important; width: 100% !important; min-width: 100% !important;
  }}
}}
/* 오른쪽 카드의 이름-값 목록 */
.pacs-kv {{ display: flex; gap: 12px; padding: 3px 0; font-size: 13px; }}
.pacs-kv span:first-child {{ flex: none; width: 96px; color: #6B778C; }}
.pacs-kv span:last-child {{ min-width: 0; overflow-wrap: anywhere; }}

/* ---- 사이드바 */
[data-testid="stSidebarUserContent"] {{ padding-top: 8px; }}
.pacs-side-logo {{ display: flex; align-items: center; gap: 12px; padding: 0 4px; }}
.pacs-side-mark {{
  flex: none; width: 40px; height: 40px; border-radius: 10px; background: {ACCENT};
  display: flex; align-items: center; justify-content: center;
}}
.pacs-side-name {{
  font-family: 'Space Grotesk', sans-serif; font-weight: 600; font-size: 23px; letter-spacing: .01em;
  color: #FFFFFF; white-space: nowrap;
}}
.pacs-side-name span {{ color: #7F93AD; font-weight: 500; }}
.pacs-side-section {{ margin: 28px 0 0 0; padding: 0 12px; font-size: 11px; font-weight: 600; letter-spacing: .08em; color: #8396AF; }}

/* 메뉴(라디오)를 버튼 목록처럼: 동그라미를 숨기고 줄 전체를 누르는 영역으로 */
[data-testid="stSidebar"] [data-testid="stRadioGroup"] {{ gap: 4px; width: 100%; }}
[data-testid="stSidebar"] .st-key-current_page,
[data-testid="stSidebar"] [data-testid="stRadio"], [data-testid="stSidebar"] [data-testid="stRadio"] > div,
[data-testid="stSidebar"] [data-testid="stRadioGroup"] > div {{ width: 100%; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"] {{
  display: flex; align-items: center; gap: 12px; width: 100%; box-sizing: border-box;
  min-height: 44px; margin: 0; padding: 0 12px; border-radius: 8px; color: #A9BBD3; cursor: pointer;
}}
/* 라디오 동그라미(글자 앞 원)만 숨긴다. 실제 input은 그대로 있어 키보드·클릭 동작은 같다 */
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {{ display: none; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div {{ padding-left: 0; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"]::before {{
  content: ""; flex: none; width: 18px; height: 18px; background-color: currentColor;
  -webkit-mask-size: contain; mask-size: contain; -webkit-mask-repeat: no-repeat; mask-repeat: no-repeat;
}}
{_MENU_ICON_CSS}
[data-testid="stSidebar"] [data-testid="stRadioOption"] p {{ font-size: 14px; color: inherit; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"]:hover {{ background: #13263D; color: #FFFFFF; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"]:has(input:checked) {{ background: #1A3352; color: #FFFFFF; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"]:has(input:checked) p {{ font-weight: 500; }}
[data-testid="stSidebar"] [data-testid="stRadioOption"]:has(input:focus-visible) {{ outline: 2px solid #5B8DEF; outline-offset: 1px; }}

/* 계정 영역은 사이드바 맨 아래로 */
[data-testid="stSidebarUserContent"] > div > [data-testid="stVerticalBlock"] {{ min-height: calc(100vh - 110px); }}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.pacs-side-user) {{
  margin-top: auto; border-top: 1px solid #1E3149; padding-top: 16px;
}}
.pacs-side-user {{ display: flex; align-items: center; gap: 10px; min-width: 0; padding-bottom: 8px; }}
.pacs-side-avatar {{
  flex: none; width: 36px; height: 36px; border-radius: 50%; background: #1A3352; color: #CFE0F7;
  display: flex; align-items: center; justify-content: center; font-weight: 600; font-size: 14px;
}}
.pacs-side-who {{ min-width: 0; flex: 1; display: flex; align-items: center; gap: 8px; }}
.pacs-side-email {{ min-width: 0; font-size: 13px; color: #FFFFFF; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
/* 역할 배지: 이메일 옆, 방패 아이콘 + 역할 이름 */
.pacs-role-badge {{
  flex: none; display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px 3px 6px; border-radius: 999px;
  background: {ACCENT}; color: #FFFFFF; font-size: 12px; font-weight: 600; line-height: 1.3;
}}
.pacs-role-badge::before {{
  content: ""; flex: none; width: 12px; height: 12px; background-color: currentColor;
  -webkit-mask: url("{SHIELD_URI}") center / contain no-repeat; mask: url("{SHIELD_URI}") center / contain no-repeat;
}}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {{ color: #8396AF; }}
[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"] {{
  background: transparent; border: 1px solid #2A4161; color: #CFDBEA; min-height: 40px;
}}
[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"]:hover {{ border-color: #5B8DEF; color: #FFFFFF; }}
</style>
"""
