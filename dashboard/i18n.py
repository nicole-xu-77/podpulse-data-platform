"""Interface language for the dashboard: English (default), 中文, Español.

Every visible string is written inline as t(english, chinese, spanish), so each page keeps its three
versions side by side and nothing can go missing. The choice lives in st.session_state["lang"] and
in the URL (?lang=zh), so a link can open the dashboard straight in one language.
Data values (category, show and episode names) stay as they are in the warehouse.
"""
import streamlit as st

LANGUAGES = {"en": "English", "zh": "中文", "es": "Español"}


def lang() -> str:
    if "lang" not in st.session_state:                       # first visit: take ?lang= from the URL if valid
        code = st.query_params.get("lang", "en")
        st.session_state.lang = code if code in LANGUAGES else "en"
    return st.session_state.lang


def t(en: str, zh: str, es: str) -> str:
    return {"en": en, "zh": zh, "es": es}[lang()]


def language_picker():
    """Sidebar selector; keeps the URL in sync so the current view can be shared in that language."""
    lang()
    st.sidebar.radio("🌐 Language / 语言 / Idioma", list(LANGUAGES), key="lang",
                     format_func=LANGUAGES.get, horizontal=True)
    if st.query_params.get("lang") != st.session_state.lang:
        if st.session_state.lang == "en":
            st.query_params.pop("lang", None)
        else:
            st.query_params["lang"] = st.session_state.lang


DAYS = {
    "Monday": ("周一", "lunes"), "Tuesday": ("周二", "martes"), "Wednesday": ("周三", "miércoles"),
    "Thursday": ("周四", "jueves"), "Friday": ("周五", "viernes"), "Saturday": ("周六", "sábado"),
    "Sunday": ("周日", "domingo"),
}


def day_name(english: str) -> str:
    """Translate a weekday name coming from dim_date."""
    zh, es = DAYS.get(english, (english, english))
    return t(english, zh, es)
