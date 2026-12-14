"""로그인 화면 전용 스타일과 왼쪽 소개 영역(HTML).

- 이 CSS는 로그인 화면에서만 st.html로 넣는다. 로그인하면 다음 실행에서 그려지지 않으므로 다른 화면에는 남지 않는다.
- 입력칸·버튼은 Streamlit 위젯(st.form, st.text_input)을 그대로 쓰고 모양만 바꾼다. 비밀번호를 HTML로 받지 않는다.
- Streamlit 내부 이름(data-testid)에 기대는 선택자는 버전이 바뀌면 깨질 수 있다. 깨져도 기본 모양으로 돌아갈 뿐
  로그인 동작은 그대로다.
- 왼쪽 그림은 실제 영상이 아니라 SVG로 그린 예시다(환자 데이터 없음).
"""

import base64


def _svg_uri(svg: str) -> str:
    """SVG를 <img src>용 data URI로 바꾼다. st.html은 보안을 위해 인라인 <svg>를 지우므로 그림은 <img>로 넣는다."""
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


_LOGO_SVG = _svg_uri(
    """<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round">
        <rect x="3" y="3" width="18" height="18" rx="3"></rect><path d="M12 7v10M7 12h10"></path>
      </svg>"""
)

_VIEWER_SVG = _svg_uri(
    """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 260">
        <rect width="480" height="260" fill="#030A14"></rect>
        <path d="M0 52H480M0 104H480M0 156H480M0 208H480M96 0V260M192 0V260M288 0V260M384 0V260"
          stroke="#13243A" stroke-width="1"></path>
        <path d="M240 18 C238 70 236 150 240 250" stroke="#2B4363" stroke-width="10" stroke-linecap="round" fill="none"></path>
        <path d="M226 40 C150 46 104 110 100 236 L222 236 C226 160 228 90 226 40Z" fill="#14263D"></path>
        <path d="M254 40 C330 46 376 110 380 236 L258 236 C254 160 252 90 254 40Z" fill="#14263D"></path>
        <rect x="292" y="118" width="64" height="70" rx="3" fill="none" stroke="#F2C14E" stroke-width="2"
          stroke-dasharray="6 4"></rect>
        <line x1="132" y1="170" x2="196" y2="128" stroke="#FF7AB6" stroke-width="2"></line>
        <circle cx="132" cy="170" r="4" fill="#FF7AB6"></circle>
        <circle cx="196" cy="128" r="4" fill="#FF7AB6"></circle>
        <rect x="140" y="104" width="64" height="20" rx="4" fill="#FF7AB6"></rect>
        <text x="172" y="118" text-anchor="middle" font-family="Space Grotesk, sans-serif" font-size="12"
          font-weight="600" fill="#1A0612">12.8 mm</text>
        <rect x="292" y="96" width="78" height="18" rx="4" fill="#F2C14E"></rect>
        <text x="331" y="109" text-anchor="middle" font-family="IBM Plex Sans KR, sans-serif" font-size="11"
          font-weight="600" fill="#1C1405">의심 음영</text>
      </svg>"""
)

_INFO_SVG = _svg_uri(
    """<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#1D5FD1" stroke-width="1.8"
    stroke-linecap="round" stroke-linejoin="round">
    <circle cx="12" cy="12" r="9"></circle><path d="M12 11v5M12 8h.01"></path>
  </svg>"""
)

ACCENT = "#1D5FD1"
ACCENT_HOVER = "#164AA6"

LOGIN_CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+KR:wght@400;500;600;700&family=Space+Grotesk:wght@500;600&display=swap');

/* 로그인 화면에서는 상단 툴바(Deploy 등)를 숨기고 배경·여백을 정리한다 */
[data-testid="stHeader"] {{ display: none; }}
[data-testid="stAppViewContainer"], .stApp {{ background: #F4F6F9; }}
[data-testid="stMainBlockContainer"], .block-container {{
  max-width: none !important;
  padding: 24px 32px !important;
}}
.stApp, .stApp input, .stApp button, .stApp label, .stApp p {{
  font-family: 'IBM Plex Sans KR', 'Source Sans Pro', system-ui, sans-serif;
}}

/* 오른쪽 로그인 폼 */
.stApp h1 {{
  font-size: 30px !important; font-weight: 700 !important; letter-spacing: -0.01em;
  color: #0F172A; padding: 0 0 4px 0 !important;
}}
[data-testid="stForm"] {{ border: 0 !important; padding: 0 !important; background: transparent; }}
.stTextInput label p {{ font-size: 14px !important; font-weight: 500; color: #1E293B; }}
.stTextInput [data-baseweb="input"] {{
  height: 48px; border-radius: 10px !important; border: 1px solid #D5DBE5 !important; background: #FFFFFF !important;
}}
.stTextInput [data-baseweb="input"]:focus-within {{
  border-color: {ACCENT} !important; box-shadow: 0 0 0 3px rgba(29, 95, 209, .15);
}}
.stTextInput [data-baseweb="input"] div, .stTextInput input, .stTextInput button {{ background: #FFFFFF !important; }}
.stTextInput input {{ font-size: 15px !important; color: #0F172A; padding-left: 14px; }}
.stTextInput input::placeholder {{ color: #8A94A6; }}
[data-testid="stFormSubmitButton"] button {{
  height: 50px; margin-top: 8px; border-radius: 10px; border: 0;
  background: {ACCENT}; color: #FFFFFF; font-size: 16px; font-weight: 600;
}}
[data-testid="stFormSubmitButton"] button:hover {{ background: {ACCENT_HOVER}; color: #FFFFFF; border: 0; }}
[data-testid="stFormSubmitButton"] button p {{ font-size: 16px; font-weight: 600; }}

/* 왼쪽 소개 영역 */
.pacs-brand {{
  box-sizing: border-box; min-height: calc(100vh - 48px); border-radius: 20px;
  background: #0C1B2E; color: #E6EDF7; padding: 48px 56px;
  display: flex; flex-direction: column; justify-content: space-between; gap: 40px;
}}
.pacs-brand-logo {{ display: flex; align-items: center; gap: 12px; }}
.pacs-brand-mark {{
  width: 36px; height: 36px; border-radius: 9px; background: {ACCENT};
  display: flex; align-items: center; justify-content: center;
}}
.pacs-brand-name {{ font-family: 'Space Grotesk', sans-serif; font-weight: 600; font-size: 20px; letter-spacing: .02em; }}
.pacs-brand-name span {{ color: #7F93AD; font-weight: 500; }}
.pacs-brand-body {{ display: flex; flex-direction: column; gap: 28px; max-width: 520px; }}
.pacs-viewer {{
  border: 1px solid #22344D; border-radius: 14px; background: #071322; padding: 14px;
  display: flex; flex-direction: column; gap: 10px;
}}
.pacs-viewer-meta {{ display: flex; justify-content: space-between; font-size: 12px; color: #7F93AD; }}
.pacs-viewer-img {{ width: 100%; height: auto; display: block; border-radius: 8px; }}
.pacs-chips {{ display: flex; gap: 8px; flex-wrap: wrap; }}
.pacs-chips span {{ font-size: 12px; padding: 4px 10px; border-radius: 999px; background: #10233A; color: #A9BBD3; }}
.pacs-brand h2 {{ margin: 0; padding: 0; font-size: 32px; line-height: 1.35; font-weight: 600; color: #FFFFFF; }}
.pacs-brand-desc {{ margin: 12px 0 0 0; font-size: 15px; line-height: 1.7; color: #A9BBD3; }}
.pacs-brand-foot {{ margin: 0; font-size: 12px; color: #8396AF; }}

/* 폼 너비: 화면이 넓어도 좁아도 폼은 읽기 좋은 너비로 가운데 둔다 */
.st-key-login-form {{ max-width: 440px; width: 100%; margin: 0 auto; }}

/* 안내 상자 */
.pacs-login-note {{
  display: flex; gap: 12px; align-items: flex-start; margin-top: 8px;
  padding: 14px 16px; border-radius: 10px; background: #EAF0F9; color: #34445C;
  font-size: 13px; line-height: 1.6;
}}
.pacs-note-icon {{ flex: none; margin-top: 2px; }}

/* 좁은 화면(태블릿·휴대폰)에서는 소개 영역을 숨기고 폼만 보인다 */
/* 높이가 낮은 화면(노트북 창을 줄였을 때 등): 예시 그림을 빼서 소개 영역이 한 화면에 들어오게 한다 */
@media (max-height: 860px) {{
  .pacs-viewer {{ display: none; }}
  .pacs-brand {{ padding: 36px 44px; gap: 24px; }}
}}

/* 소개 영역이 든 칸까지 숨겨야 폼이 오른쪽 절반으로 밀리지 않는다 */
@media (max-width: 900px) {{
  .pacs-brand {{ display: none; }}
  [data-testid="stColumn"]:has(.pacs-brand) {{ display: none; }}
  [data-testid="stMainBlockContainer"], .block-container {{ padding: 12vh 20px 32px !important; }}
}}
</style>
"""

BRAND_PANEL_HTML = f"""
<section class="pacs-brand">
  <div class="pacs-brand-logo">
    <div class="pacs-brand-mark">
      <img src="{_LOGO_SVG}" alt="" width="20" height="20">
    </div>
    <div class="pacs-brand-name">PACS<span> Prototype</span></div>
  </div>
  <div class="pacs-brand-body">
    <div class="pacs-viewer">
      <div class="pacs-viewer-meta"><span>CR · Chest PA</span><span>WL 40 / WW 400</span></div>
      <img src="{_VIEWER_SVG}" alt="" class="pacs-viewer-img">
      <div class="pacs-chips"><span>AI 분류 · 폐렴 의심</span><span>박스 주석 2개</span><span>측정 1건</span></div>
    </div>
    <div>
      <h2>흉부 X-ray 판독 흐름을<br>한 화면에서</h2>
      <p class="pacs-brand-desc">케이스 배정부터 영상 뷰어, 병변 주석, AI 분류, 거리·넓이 측정, 리포트까지 웹에서 이어서 진행합니다.</p>
    </div>
  </div>
  <p class="pacs-brand-foot">초급프로젝트 PBL Term Project · PACS 프로토타입 · 김진우 장건희 김시온</p>
</section>
"""

LOGIN_NOTE_HTML = f"""
<div class="pacs-login-note">
  <img src="{_INFO_SVG}" alt="" width="18" height="18" class="pacs-note-icon">
  <div>계정은 관리자가 발급합니다. 계정이 없거나 비밀번호를 잊었다면 관리자에게 문의하세요.</div>
</div>
"""
