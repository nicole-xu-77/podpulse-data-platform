import altair as alt
import streamlit as st

from db import has_table, note, query
from i18n import t

st.title(t("Recommendations and audience overlap (graph)", "推荐与听众重合（图数据库）",
           "Recomendaciones y solapamiento de audiencias (grafo)"))
st.write(t("These results come from the Neo4j property graph "
           "(User → LISTENED → Episode → EPISODE_OF → Show → IN_CATEGORY → Category). "
           "Relationship questions like 'people who listen like you also played…' are one pattern in Cypher "
           "but several self-joins in SQL.",
           "这些结果来自 Neo4j 属性图"
           "（User → LISTENED → Episode → EPISODE_OF → Show → IN_CATEGORY → Category）。"
           "像“和你口味相似的人还听了……”这类关系问题，在 Cypher 里只需要一个模式匹配，在 SQL 里却要写好几次自连接。",
           "Estos resultados salen del grafo de propiedades en Neo4j "
           "(User → LISTENED → Episode → EPISODE_OF → Show → IN_CATEGORY → Category). "
           "Preguntas de relaciones como 'quienes escuchan como tú también pusieron…' son un solo patrón en Cypher, "
           "pero varias autouniones en SQL."))

if not has_table("graph_recommendations"):
    st.warning(t("Graph results are missing from the data file. Run the full pipeline (with Neo4j) to add them.",
                 "数据文件里没有图计算结果。请运行完整的 pipeline（包括 Neo4j）来生成。",
                 "Faltan los resultados del grafo en el archivo de datos. Ejecuta el pipeline completo (con Neo4j) para añadirlos."))
    st.stop()

st.subheader(t("Episodes recommended for a listener", "为某位听众推荐的剧集", "Episodios recomendados para un oyente"))
users = query("SELECT DISTINCT user_id FROM graph_recommendations ORDER BY user_id").user_id.tolist()
uid = st.selectbox(t("Listener", "听众", "Oyente"), users, index=users.index(10100) if 10100 in users else 0)

profile = query("""
    SELECT u.plan_name, u.user_country, count(*) AS sessions, count(DISTINCT f.episode_key) AS episodes,
           round(sum(f.listened_seconds) / 3600, 1) AS hours
    FROM fact_listening_session f
    JOIN dim_user u USING (user_key)
    WHERE u.user_id = ?
    GROUP BY ALL
    ORDER BY sessions DESC
""", (int(uid),))
current = query("SELECT plan_name, user_country FROM dim_user WHERE user_id = ? AND is_current = 1", (int(uid),)).iloc[0]
c1, c2, c3, c4 = st.columns(4)
c1.metric(t("Current plan", "当前套餐", "Plan actual"), current.plan_name)
c2.metric(t("Country", "国家", "País"), current.user_country or "n/a")
c3.metric(t("Episodes played", "听过的剧集", "Episodios escuchados"), f"{int(profile.episodes.sum()):,}")
c4.metric(t("Hours listened", "收听时长（小时）", "Horas escuchadas"), f"{profile.hours.sum():,.1f}")

recs = query("""
    SELECT rank, episode_title AS episode, show_title AS show,
           similar_listeners, similarity_score
    FROM graph_recommendations WHERE user_id = ? ORDER BY rank
""", (int(uid),))
st.dataframe(recs.rename(columns={
    "rank": t("rank", "排名", "puesto"), "episode": t("episode", "剧集", "episodio"), "show": t("show", "节目", "programa"),
    "similar_listeners": t("similar listeners who played it", "听过它的相似听众数", "oyentes similares que lo escucharon"),
    "similarity_score": t("similarity score", "相似度得分", "puntuación de similitud"),
}), hide_index=True, width="stretch")
note(t("Collaborative filtering in Cypher: find the 25 listeners who share the most episodes with this user, "
       "then rank the episodes they played that this user has not heard yet, by how many of those listeners "
       "played each one (ties broken by total shared episodes).",
       "用 Cypher 实现的协同过滤：先找出和这位听众共同听过剧集最多的 25 个人，"
       "再从这些人听过、而这位听众还没听过的剧集里，按听过的人数排序（人数相同时按共同剧集总数排序）。",
       "Filtrado colaborativo en Cypher: se buscan los 25 oyentes que comparten más episodios con este usuario y "
       "se ordenan los episodios que ellos escucharon y este usuario aún no, según cuántos de esos oyentes "
       "escucharon cada uno (los empates se deciden por el total de episodios compartidos)."))

with st.expander(t("Cypher query behind this table", "这张表背后的 Cypher 查询", "Consulta Cypher de esta tabla")):
    st.code("""MATCH (me:User {user_id: $uid})-[:LISTENED]->(e:Episode)<-[:LISTENED]-(peer:User)
WITH me, peer, count(DISTINCT e) AS shared_episodes
ORDER BY shared_episodes DESC, peer.user_id
LIMIT 25
MATCH (peer)-[:LISTENED]->(rec:Episode)-[:EPISODE_OF]->(s:Show)
WHERE NOT EXISTS { (me)-[:LISTENED]->(rec) }
RETURN rec.title, s.title, count(DISTINCT peer) AS similar_listeners, sum(shared_episodes) AS similarity_score
ORDER BY similar_listeners DESC, similarity_score DESC
LIMIT 10""", language="cypher")

st.subheader(t("Which shows share a show's audience?", "哪些节目和它的听众重合最多？", "¿Qué programas comparten la audiencia de un programa?"))
shows = query("""
    SELECT DISTINCT o.show_id, e.show_title, o.audience_size
    FROM graph_show_overlap o
    JOIN (SELECT DISTINCT show_id, show_title FROM dim_episode) e USING (show_id)
    ORDER BY o.audience_size DESC
""")
by_id = shows.set_index("show_id")
LISTENERS = t("listeners", "位听众", "oyentes")
default = shows.show_id.tolist().index(213) if 213 in shows.show_id.tolist() else 0
sid = st.selectbox(t("Show", "节目", "Programa"), shows.show_id.tolist(), index=default,
                   format_func=lambda s: f"{by_id.loc[s, 'show_title']} ({by_id.loc[s, 'audience_size']} {LISTENERS})")
ov = query("""
    SELECT other_show_title AS show, shared_listeners, pct_of_audience / 100 AS share
    FROM graph_show_overlap WHERE show_id = ? ORDER BY rank
""", (int(sid),))
SHARE_ALSO = t("Share of this show's listeners who also listen", "该节目听众中也听这个节目的比例",
               "Parte de los oyentes de este programa que también lo escuchan")
SHARED = t("Shared listeners", "共同听众", "Oyentes compartidos")
st.altair_chart(
    alt.Chart(ov).mark_bar().encode(
        y=alt.Y("show:N", sort="-x", title=None),
        x=alt.X("share:Q", title=SHARE_ALSO, axis=alt.Axis(format="%")),
        color=alt.value("#5B4CDB"),
        tooltip=[alt.Tooltip("show", title=t("Show", "节目", "Programa")), alt.Tooltip("shared_listeners", title=SHARED),
                 alt.Tooltip("share:Q", title=t("Share", "占比", "Proporción"), format=".1%")],
    ).properties(height=320),
    width="stretch")
note(t("The best cross-promotion partners are the shows at the top: a large share of this show's audience already listens to them.",
       "最适合交叉推广的是排在最上面的节目：这个节目的听众里已经有很大一部分在听它们了。",
       "Los mejores socios para promoción cruzada son los programas de arriba: gran parte de la audiencia de este programa ya los escucha."))

st.subheader(t("Audience overlap between categories", "分类之间的听众重合", "Solapamiento de audiencias entre categorías"))
cat = query("SELECT category, other_category, pct_overlap / 100 AS share, shared_listeners, listeners FROM graph_category_overlap")
ROW = t("Listeners of this category…", "这个分类的听众……", "Los oyentes de esta categoría…")
COL = t("…also listen to this category", "……也听这个分类", "…también escuchan esta categoría")
st.altair_chart(
    alt.Chart(cat).mark_rect().encode(
        x=alt.X("other_category:N", title=COL),
        y=alt.Y("category:N", title=ROW),
        color=alt.Color("share:Q", title=t("Share", "占比", "Proporción"), scale=alt.Scale(scheme="purples"), legend=alt.Legend(format="%")),
        tooltip=[alt.Tooltip("category", title=ROW), alt.Tooltip("other_category", title=COL),
                 alt.Tooltip("share:Q", title=t("Share", "占比", "Proporción"), format=".1%"),
                 alt.Tooltip("shared_listeners", title=SHARED),
                 alt.Tooltip("listeners", title=t("Listeners", "听众人数", "Oyentes"))],
    ).properties(height=380),
    width="stretch")
note(t("Read each row: of the listeners of the row's category, what share also listen to the column's category. "
       "True Crime is the hub: over 90% of every other category's listeners also play it.",
       "按行读：该行分类的听众中，有多少比例也听这一列的分类。"
       "True Crime 是中心：其他每个分类都有超过 90% 的听众也听 True Crime。",
       "Se lee por filas: de los oyentes de la categoría de la fila, qué parte escucha también la de la columna. "
       "True Crime es el centro: más del 90% de los oyentes de cualquier otra categoría también la escucha."))
