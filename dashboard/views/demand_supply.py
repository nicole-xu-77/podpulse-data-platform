import altair as alt
import streamlit as st

from db import PAIR_COLORS, note, query
from i18n import t

st.title(t("Listener demand vs. market supply", "听众需求与市场供给", "Demanda de los oyentes vs. oferta del mercado"))
st.write(t("Which categories do PodPulse listeners spend their time on, and how much new content is the "
           "podcast market publishing in them? A large positive gap means listeners want more than the market supplies.",
           "PodPulse 的听众把时间花在哪些分类上？播客市场在这些分类里又发布了多少新内容？"
           "差距为正且越大，说明听众想要的比市场提供的越多。",
           "¿En qué categorías pasan su tiempo los oyentes de PodPulse y cuánto contenido nuevo publica el mercado "
           "en ellas? Una brecha positiva grande significa que los oyentes quieren más de lo que ofrece el mercado."))

df = query("""
    WITH total AS (SELECT sum(listened_seconds) AS s FROM fact_listening_session)
    SELECT c.top_category AS category,
           sum(f.listened_seconds * b.allocation_weight) / (SELECT s FROM total) AS demand_share,
           c.live_api_supply_share AS supply_share,
           c.live_api_episodes AS new_episodes,
           c.live_api_new_releases AS new_releases,
           sum(f.listened_seconds * b.allocation_weight) / 3600 AS hours
    FROM fact_listening_session f
    JOIN bridge_episode_category b USING (episode_key)
    JOIN dim_category c USING (category_key)
    GROUP BY ALL
""")
df["gap"] = df.demand_share - df.supply_share
df = df.sort_values("gap", ascending=False).reset_index(drop=True)

top = df.iloc[0]
c1, c2, c3 = st.columns(3)
c1.metric(t("Most under-supplied category", "供给最不足的分类", "Categoría con menos oferta"), top.category)
c2.metric(t(f"{top.category}: share of listening", f"{top.category}：收听占比", f"{top.category}: parte de la escucha"),
          f"{top.demand_share:.1%}")
c3.metric(t(f"{top.category}: share of new episodes", f"{top.category}：新剧集占比", f"{top.category}: parte de episodios nuevos"),
          f"{top.supply_share:.1%}",
          help=t(f"Supply is {top.gap * 100:.1f} percentage points below demand",
                 f"供给比需求低 {top.gap * 100:.1f} 个百分点",
                 f"La oferta está {top.gap * 100:.1f} puntos porcentuales por debajo de la demanda"))

DEMAND = t("Share of PodPulse listening", "PodPulse 收听占比", "Parte de la escucha en PodPulse")
SUPPLY = t("Share of new episodes (market)", "新剧集占比（市场）", "Parte de episodios nuevos (mercado)")
SHARE = t("Share", "占比", "Proporción")
CATEGORY = t("Category", "分类", "Categoría")
MEASURE = t("Measure", "指标", "Medida")

long = df.melt(id_vars=["category", "gap"], value_vars=["demand_share", "supply_share"],
               var_name="measure", value_name="share")
long["measure"] = long.measure.map({"demand_share": DEMAND, "supply_share": SUPPLY})
order = df.category.tolist()
st.altair_chart(
    alt.Chart(long).mark_bar().encode(
        y=alt.Y("category:N", sort=order, title=None),
        x=alt.X("share:Q", title=SHARE, axis=alt.Axis(format="%")),
        color=alt.Color("measure:N", title=None, scale=alt.Scale(domain=[DEMAND, SUPPLY], range=PAIR_COLORS),
                        legend=alt.Legend(orient="top", labelLimit=0)),
        yOffset=alt.YOffset("measure:N", sort=[DEMAND, SUPPLY]),
        tooltip=[alt.Tooltip("category", title=CATEGORY), alt.Tooltip("measure", title=MEASURE),
                 alt.Tooltip("share:Q", title=SHARE, format=".1%")],
    ).properties(height=460),
    width="stretch")

snap = query("SELECT max(live_snapshot_utc) AS t FROM dim_category").t[0]
note(t(f"Demand: listening time per category from the warehouse, split across a show's categories with bridge "
       f"weights so nothing is counted twice. Supply: newly published episodes from the Podcast Index API "
       f"(Gold table built {snap} UTC), mapped onto the PodPulse category list. Categories are sorted by the gap.",
       f"需求：数据仓库中每个分类的收听时长；一个节目属于多个分类时，按桥接表的权重分摊，避免重复计算。"
       f"供给：Podcast Index API 上新发布的剧集（Gold 表生成于 {snap} UTC），映射到 PodPulse 的分类体系。分类按差距排序。",
       f"Demanda: tiempo de escucha por categoría según el almacén, repartido entre las categorías de cada programa "
       f"con los pesos de la tabla puente para no contar nada dos veces. Oferta: episodios recién publicados en la API "
       f"de Podcast Index (tabla Gold generada el {snap} UTC), asignados a las categorías de PodPulse. "
       f"Las categorías están ordenadas por la brecha."))

st.subheader(t("Numbers", "具体数字", "Cifras"))
table = df.assign(
    listen=(df.demand_share * 100).round(1),
    supply=(df.supply_share * 100).round(1),
    gap_pts=(df.gap * 100).round(1),
    hours=df.hours.round(0).astype(int),
)[["category", "hours", "listen", "supply", "gap_pts", "new_episodes", "new_releases"]]
st.dataframe(table.rename(columns={
    "category": t("category", "分类", "categoría"),
    "hours": t("hours", "小时", "horas"),
    "listen": t("share of listening %", "收听占比 %", "parte de la escucha %"),
    "supply": t("share of new episodes %", "新剧集占比 %", "parte de episodios nuevos %"),
    "gap_pts": t("gap (points)", "差距（百分点）", "brecha (puntos)"),
    "new_episodes": t("new episodes (API)", "新剧集数（API）", "episodios nuevos (API)"),
    "new_releases": t("released within 7 days", "7 天内发布", "publicados en 7 días"),
}), hide_index=True, width="stretch")

st.subheader(t("By language", "按语言", "Por idioma"))
lang_df = query("""
    SELECT language_name AS language, pp_sessions AS sessions, pp_session_share AS demand_share,
           api_episodes AS new_episodes, api_episode_share AS supply_share
    FROM gold_language_engagement_vs_supply
    ORDER BY sessions DESC
""")
DEMAND_S = t("Share of PodPulse sessions", "PodPulse 收听次数占比", "Parte de las sesiones de PodPulse")
lang_long = lang_df.melt(id_vars="language", value_vars=["demand_share", "supply_share"], var_name="measure", value_name="share")
lang_long["measure"] = lang_long.measure.map({"demand_share": DEMAND_S, "supply_share": SUPPLY})
st.altair_chart(
    alt.Chart(lang_long).mark_bar().encode(
        x=alt.X("language:N", sort=lang_df.language.tolist(), title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("share:Q", axis=alt.Axis(format="%"), title=SHARE),
        color=alt.Color("measure:N", title=None, scale=alt.Scale(domain=[DEMAND_S, SUPPLY], range=PAIR_COLORS),
                        legend=alt.Legend(orient="top", labelLimit=0)),
        xOffset=alt.XOffset("measure:N", sort=[DEMAND_S, SUPPLY]),
        tooltip=[alt.Tooltip("language", title=t("Language", "语言", "Idioma")), alt.Tooltip("measure", title=MEASURE),
                 alt.Tooltip("share:Q", title=SHARE, format=".1%")],
    ).properties(height=300),
    width="stretch")
note(t("From the Gold table language_engagement_vs_supply. 'Other' covers languages outside the five PodPulse catalog languages.",
       "数据来自 Gold 表 language_engagement_vs_supply。“Other” 指 PodPulse 曲库五种语言以外的其他语言。",
       "Datos de la tabla Gold language_engagement_vs_supply. 'Other' agrupa los idiomas fuera de los cinco del catálogo de PodPulse."))
