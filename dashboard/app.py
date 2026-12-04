"""PodPulse dashboard: entry point. Run with  streamlit run dashboard/app.py"""
import streamlit as st

from db import DB_PATH, query
from i18n import language_picker, t

st.set_page_config(page_title="PodPulse Analytics", page_icon="🎧", layout="wide")

if not DB_PATH.exists():
    st.error(f"Data file not found: {DB_PATH}. Run the pipeline first (docker compose up) to create it.")
    st.stop()

language_picker()

pages = [
    st.Page("views/overview.py", title=t("Overview", "总览", "Resumen"), icon="📊", default=True),
    st.Page("views/demand_supply.py", title=t("Demand vs. supply", "需求与供给", "Demanda vs. oferta"), icon="⚖️"),
    st.Page("views/plan_changes.py", title=t("Plan changes (SCD2)", "套餐变更（SCD2）", "Cambios de plan (SCD2)"), icon="🔁"),
    st.Page("views/trends.py", title=t("Listening patterns", "收听规律", "Patrones de escucha"), icon="📈"),
    st.Page("views/recommendations.py", title=t("Recommendations (graph)", "推荐（图数据库）", "Recomendaciones (grafo)"), icon="🕸️"),
    st.Page("views/agent.py", title=t("Ask the data (AI agent)", "数据问答（AI 智能体）", "Pregunta a los datos (agente IA)"), icon="💬"),
]
nav = st.navigation(pages)

with st.sidebar:
    st.markdown("### PodPulse")
    st.caption(t("Podcast analytics platform: API ingestion, Medallion pipeline, "
                 "MySQL star schema with SCD Type 2, Neo4j graph.",
                 "播客数据分析平台：API 数据采集、Medallion 数据管道、"
                 "带 SCD Type 2 的 MySQL 星型模型、Neo4j 图数据库。",
                 "Plataforma de analítica de pódcasts: ingesta por API, pipeline Medallion, "
                 "esquema en estrella en MySQL con SCD tipo 2 y grafo en Neo4j."))
    info = query("SELECT built_at_utc FROM export_info")
    st.caption(t("Data built", "数据生成时间", "Datos generados el") + f" {info.built_at_utc[0]} UTC")
    st.caption(t("Listening data is synthetic (776 users, 11,820 sessions); "
                 "market supply comes from a live Podcast Index snapshot.",
                 "收听数据为模拟数据（776 名用户，11,820 次收听）；"
                 "市场供给数据来自 Podcast Index 的实时快照。",
                 "Los datos de escucha son sintéticos (776 usuarios, 11.820 sesiones); "
                 "la oferta del mercado viene de una captura real de Podcast Index."))
    st.markdown(f"[{t('GitHub repository', 'GitHub 仓库', 'Repositorio en GitHub')}]"
                "(https://github.com/nicole-xu-77/podpulse-data-platform)")

nav.run()
