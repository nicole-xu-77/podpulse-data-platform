import altair as alt
import streamlit as st

from db import PLAN_COLORS, PLAN_ORDER, note, query
from i18n import t

st.title(t("PodPulse listening overview", "PodPulse 收听总览", "Resumen de escucha de PodPulse"))
st.write(t("Where listeners spend their time, and how many finish what they start. "
           "Every number comes from the star-schema warehouse (one row per listening session).",
           "听众把时间花在哪里，又有多少人会把节目听完。"
           "所有数字都来自星型模型数据仓库（每次收听一行）。",
           "En qué pasan su tiempo los oyentes y cuántos terminan lo que empiezan. "
           "Cada cifra sale del almacén en esquema de estrella (una fila por sesión de escucha)."))

k = query("""
    SELECT count(*) AS sessions,
           count(DISTINCT u.user_id) AS listeners,
           sum(f.listened_seconds) / 3600 AS hours,
           avg(f.completed_flag) AS completion,
           avg(f.listen_ratio) AS heard
    FROM fact_listening_session f
    JOIN dim_user u USING (user_key)
""").iloc[0]

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric(t("Listening sessions", "收听次数", "Sesiones de escucha"), f"{k.sessions:,.0f}")
c2.metric(t("Listeners", "听众人数", "Oyentes"), f"{k.listeners:,.0f}")
c3.metric(t("Hours listened", "收听时长（小时）", "Horas escuchadas"), f"{k.hours:,.0f}")
c4.metric(t("Completion rate", "完播率", "Tasa de finalización"), f"{k.completion:.1%}",
          help=t("Share of sessions where the listener heard at least 90% of the episode",
                 "听完至少 90% 内容的收听次数占比",
                 "Porcentaje de sesiones en las que el oyente escuchó al menos el 90% del episodio"))
c5.metric(t("Avg. share of episode heard", "平均收听比例", "Parte media del episodio escuchada"), f"{k.heard:.1%}")

PLAN = t("Plan", "套餐", "Plan")
st.subheader(t("Monthly listening by subscription plan", "各订阅套餐的月度收听", "Escucha mensual por plan de suscripción"))
monthly = query("""
    SELECT d.month_label AS month, u.plan_name AS plan,
           sum(f.listened_seconds) / 3600 AS hours,
           avg(f.completed_flag) AS completion
    FROM fact_listening_session f
    JOIN dim_date d USING (date_key)
    JOIN dim_user u USING (user_key)
    WHERE d.full_date BETWEEN '2026-08-01' AND '2026-10-28'
    GROUP BY ALL
    ORDER BY month, plan
""")
left, right = st.columns(2)
with left:
    st.altair_chart(
        alt.Chart(monthly).mark_bar().encode(
            x=alt.X("month:N", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("hours:Q", title=t("Hours listened", "收听时长（小时）", "Horas escuchadas")),
            color=alt.Color("plan:N", title=PLAN, scale=alt.Scale(domain=PLAN_ORDER, range=PLAN_COLORS)),
            xOffset=alt.XOffset("plan:N", sort=PLAN_ORDER),
            tooltip=[alt.Tooltip("month", title=t("Month", "月份", "Mes")), alt.Tooltip("plan", title=PLAN),
                     alt.Tooltip("hours:Q", title=t("Hours", "小时", "Horas"), format=",.0f")],
        ).properties(height=320),
        width="stretch")
with right:
    st.altair_chart(
        alt.Chart(monthly).mark_line(point=True).encode(
            x=alt.X("month:N", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("completion:Q", title=t("Completion rate", "完播率", "Tasa de finalización"), axis=alt.Axis(format="%")),
            color=alt.Color("plan:N", title=PLAN, scale=alt.Scale(domain=PLAN_ORDER, range=PLAN_COLORS)),
            tooltip=[alt.Tooltip("month", title=t("Month", "月份", "Mes")), alt.Tooltip("plan", title=PLAN),
                     alt.Tooltip("completion:Q", title=t("Completion rate", "完播率", "Tasa de finalización"), format=".1%")],
        ).properties(height=320),
        width="stretch")
note(t("August to October 2026 (the first and last partial days of the data window are left out). "
       "Each session counts under the plan the user had on that day, thanks to the SCD Type 2 user dimension.",
       "2026 年 8 月至 10 月（数据窗口首尾不完整的几天未计入）。"
       "借助 SCD Type 2 用户维度，每次收听都按用户当天所用的套餐来统计。",
       "De agosto a octubre de 2026 (se excluyen los días incompletos al inicio y al final). "
       "Cada sesión cuenta en el plan que tenía el usuario ese día, gracias a la dimensión de usuario SCD tipo 2."))

st.subheader(t("Top shows by listening time", "收听时长最高的节目", "Programas con más tiempo de escucha"))
shows = query("""
    SELECT e.show_title AS show, e.show_language AS language, e.publisher_name AS publisher,
           count(*) AS sessions, count(DISTINCT u.user_id) AS listeners,
           round(sum(f.listened_seconds) / 3600, 1) AS hours,
           round(avg(f.completed_flag) * 100, 1) AS completion
    FROM fact_listening_session f
    JOIN dim_episode e USING (episode_key)
    JOIN dim_user u USING (user_key)
    GROUP BY ALL
    ORDER BY hours DESC
    LIMIT 10
""")
st.dataframe(shows.rename(columns={
    "show": t("show", "节目", "programa"), "language": t("language", "语言", "idioma"),
    "publisher": t("publisher", "出品方", "editor"), "sessions": t("sessions", "收听次数", "sesiones"),
    "listeners": t("listeners", "听众", "oyentes"), "hours": t("hours", "小时", "horas"),
    "completion": t("completion %", "完播率 %", "finalización %")}), hide_index=True, width="stretch")

with st.expander(t("How this data was built", "这些数据是怎么来的", "Cómo se construyeron estos datos")):
    st.markdown(t("""
1. **Ingestion**: newest episodes and show metadata pulled from the Podcast Index API (signed requests, throttling, retries).
2. **Medallion pipeline**: raw JSON in Bronze, 12 quality checks with quarantine, PII tokenized with HMAC-SHA256 in Silver, demand-vs-supply tables in Gold.
3. **Warehouse**: MySQL star schema at the grain of one listening session, a weighted bridge for multi-category episodes, SCD Type 2 on subscription plans.
4. **Graph**: Neo4j property graph (User, Episode, Show, Publisher, Category) for recommendations and audience overlap.
5. **This dashboard**: reads a DuckDB export of the warehouse and the graph results, so it runs without database servers.
""", """
1. **数据采集**：从 Podcast Index API 拉取最新剧集和节目信息（请求签名、限速、失败重试）。
2. **Medallion 数据管道**：Bronze 层保存原始 JSON；Silver 层做 12 项数据质量检查（不合格数据隔离），并用 HMAC-SHA256 对个人信息做脱敏；Gold 层生成需求与供给对比表。
3. **数据仓库**：MySQL 星型模型，粒度为一次收听；用带权重的桥接表处理属于多个分类的剧集；订阅套餐使用 SCD Type 2。
4. **图数据库**：Neo4j 属性图（用户、剧集、节目、出品方、分类），用于推荐和听众重合分析。
5. **本 dashboard**：读取数据仓库和图计算结果导出的 DuckDB 文件，因此不需要数据库服务器就能运行。
""", """
1. **Ingesta**: episodios recientes y metadatos de programas desde la API de Podcast Index (peticiones firmadas, límite de ritmo, reintentos).
2. **Pipeline Medallion**: JSON en bruto en Bronze; 12 controles de calidad con cuarentena y datos personales tokenizados con HMAC-SHA256 en Silver; tablas de demanda vs. oferta en Gold.
3. **Almacén**: esquema en estrella en MySQL con una fila por sesión de escucha, tabla puente ponderada para episodios con varias categorías y SCD tipo 2 en los planes de suscripción.
4. **Grafo**: grafo de propiedades en Neo4j (Usuario, Episodio, Programa, Editor, Categoría) para recomendaciones y solapamiento de audiencias.
5. **Este panel**: lee una exportación a DuckDB del almacén y de los resultados del grafo, así que funciona sin servidores de bases de datos.
"""))
