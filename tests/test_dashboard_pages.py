"""Smoke test: every dashboard page renders on the committed DuckDB file without errors.

Uses Streamlit's built-in AppTest, so no browser or server is needed. Every page is rendered in all
three interface languages (English, Chinese, Spanish). The agent page is checked without an API key:
it must show a friendly notice instead of crashing."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "dashboard" / "app.py")
PAGES = ["overview", "demand_supply", "plan_changes", "trends", "recommendations", "agent"]
LANGS = ["en", "zh", "es"]
NOT_CONFIGURED = {"en": "not configured", "zh": "尚未配置", "es": "no está configurado"}


def test_data_file_has_all_tables():
    from db import query
    tables = set(query("SELECT table_name FROM information_schema.tables").table_name)
    expected = {"fact_listening_session", "dim_user", "dim_episode", "dim_date", "dim_device", "dim_category",
                "bridge_episode_category", "gold_category_demand_vs_supply", "gold_language_engagement_vs_supply",
                "graph_recommendations", "graph_show_overlap", "graph_category_overlap", "export_info"}
    assert expected <= tables


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("page", PAGES)
def test_page_renders(page, lang, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["lang"] = lang
    at.run()
    at.switch_page(f"views/{page}.py").run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    if page == "agent":
        assert any(NOT_CONFIGURED[lang] in i.value for i in at.info)


def test_language_from_url():
    """?lang=zh opens the dashboard in Chinese."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["lang"] = "zh"
    at.run()
    assert at.title[0].value == "PodPulse 收听总览"
