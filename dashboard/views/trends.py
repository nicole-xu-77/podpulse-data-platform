import altair as alt
import streamlit as st

from db import note, query
from i18n import day_name, t

st.title(t("Listening patterns", "收听规律", "Patrones de escucha"))
st.write(t("When, where and how long people listen: weekly trends by language, the weekly rhythm by hour, "
           "and engagement by device.",
           "人们在什么时候、用什么设备、听多久：按语言的每周趋势、一周内按小时的规律，以及不同设备的投入程度。",
           "Cuándo, dónde y cuánto escucha la gente: tendencias semanales por idioma, el ritmo semanal por hora "
           "y la implicación por dispositivo."))

HOURS = t("Hours", "小时", "Horas")
LANGUAGE = t("Language", "语言", "Idioma")
WEEK = t("Week", "周", "Semana")
SESSIONS = t("Sessions", "收听次数", "Sesiones")
COMPLETION = t("Completion rate", "完播率", "Tasa de finalización")
HEARD = t("Share of episode heard", "收听比例", "Parte del episodio escuchada")

st.subheader(t("Weekly listening hours by show language", "按节目语言的每周收听时长", "Horas de escucha semanales por idioma del programa"))
weekly = query("""
    WITH w AS (
        SELECT e.show_language AS language, d.iso_week AS week, sum(f.listened_seconds) / 3600 AS hours
        FROM fact_listening_session f
        JOIN dim_date d USING (date_key)
        JOIN dim_episode e USING (episode_key)
        WHERE d.full_date BETWEEN '2026-08-03' AND '2026-10-25'
        GROUP BY ALL
    )
    SELECT language, week, hours,
           avg(hours) OVER (PARTITION BY language ORDER BY week ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) AS moving_avg
    FROM w
    ORDER BY language, week
""")
languages = weekly.groupby("language").hours.sum().sort_values(ascending=False).index.tolist()
picked = st.multiselect(t("Languages", "语言", "Idiomas"), languages, default=languages)
data = weekly[weekly.language.isin(picked)]
base = alt.Chart(data).encode(x=alt.X("week:N", title=None, axis=alt.Axis(labelAngle=-45)))
lines = base.mark_line(color="#5B4CDB").encode(
    y=alt.Y("moving_avg:Q", title=HOURS, scale=alt.Scale(zero=False)),
    tooltip=[alt.Tooltip("language", title=LANGUAGE), alt.Tooltip("week", title=WEEK),
             alt.Tooltip("moving_avg:Q", title=t("3-week avg", "3 周移动平均", "media de 3 semanas"), format=",.1f")])
dots = base.mark_circle(color="#9AA5B1").encode(
    y=alt.Y("hours:Q", scale=alt.Scale(zero=False)),
    tooltip=[alt.Tooltip("language", title=LANGUAGE), alt.Tooltip("week", title=WEEK),
             alt.Tooltip("hours:Q", title=HOURS, format=",.1f")])
st.altair_chart(
    alt.layer(lines, dots).properties(height=110, width=820)
    .facet(row=alt.Row("language:N", sort=picked, title=None, header=alt.Header(labelAngle=0, labelAlign="left")))
    .resolve_scale(y="independent"),
    width="stretch")
note(t("12 full ISO weeks (3 Aug to 25 Oct 2026). One panel per language with its own scale, because English is "
       "far larger than the rest. Lines are 3-week moving averages from a SQL window function; dots are raw weekly hours.",
       "共 12 个完整的 ISO 周（2026 年 8 月 3 日至 10 月 25 日）。每种语言一个小图、各用各的纵轴，因为英语的量远大于其他语言。"
       "线是用 SQL 窗口函数算出的 3 周移动平均，点是每周的原始收听时长。",
       "12 semanas ISO completas (del 3 de agosto al 25 de octubre de 2026). Un panel por idioma con su propia escala, "
       "porque el inglés es mucho mayor que el resto. Las líneas son medias móviles de 3 semanas calculadas con una "
       "función de ventana en SQL; los puntos son las horas semanales sin suavizar."))

left, right = st.columns(2)
with left:
    st.subheader(t("When people listen", "大家什么时候听", "Cuándo escucha la gente"))
    heat = query("""
        SELECT d.day_name AS day, d.day_of_week AS dow, f.start_hour AS hour, count(*) AS sessions
        FROM fact_listening_session f
        JOIN dim_date d USING (date_key)
        GROUP BY ALL
    """)
    heat["day"] = heat.day.map(day_name)
    days = heat.sort_values("dow").day.drop_duplicates().tolist()
    DAY, HOUR = t("Day", "星期", "Día"), t("Hour", "小时", "Hora")
    st.altair_chart(
        alt.Chart(heat).mark_rect().encode(
            x=alt.X("hour:O", title=t("Hour of day (session start)", "一天中的小时（收听开始时间）", "Hora del día (inicio de la sesión)")),
            y=alt.Y("day:N", sort=days, title=None),
            color=alt.Color("sessions:Q", title=SESSIONS, scale=alt.Scale(scheme="blues")),
            tooltip=[alt.Tooltip("day", title=DAY), alt.Tooltip("hour", title=HOUR), alt.Tooltip("sessions", title=SESSIONS)],
        ).properties(height=260),
        width="stretch")
with right:
    st.subheader(t("Engagement by device", "不同设备的投入程度", "Implicación por dispositivo"))
    WEEKDAY, WEEKEND = t("Weekday", "工作日", "Entre semana"), t("Weekend", "周末", "Fin de semana")
    dev = query("""
        SELECT v.device_type AS device, IF(d.is_weekend = 'Y', 'Weekend', 'Weekday') AS day_type,
               count(*) AS sessions, avg(f.listen_ratio) AS heard, avg(f.completed_flag) AS completion
        FROM fact_listening_session f
        JOIN dim_device v USING (device_key)
        JOIN dim_date d USING (date_key)
        GROUP BY ALL
    """)
    dev["day_type"] = dev.day_type.map({"Weekday": WEEKDAY, "Weekend": WEEKEND})
    metric = st.radio(t("Measure", "指标", "Medida"), [COMPLETION, HEARD], horizontal=True)
    col = "completion" if metric == COMPLETION else "heard"
    st.altair_chart(
        alt.Chart(dev).mark_bar().encode(
            x=alt.X("device:N", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y(f"{col}:Q", title=metric, axis=alt.Axis(format="%")),
            color=alt.Color("day_type:N", title=None, scale=alt.Scale(domain=[WEEKDAY, WEEKEND], range=["#5B4CDB", "#F2A541"])),
            xOffset=alt.XOffset("day_type:N", sort=[WEEKDAY, WEEKEND]),
            tooltip=[alt.Tooltip("device", title=t("Device", "设备", "Dispositivo")),
                     alt.Tooltip("day_type", title=t("Day type", "日期类型", "Tipo de día")),
                     alt.Tooltip("sessions", title=SESSIONS), alt.Tooltip(f"{col}:Q", title=metric, format=".1%")],
        ).properties(height=260),
        width="stretch")

st.subheader(t("Does episode length matter?", "剧集长度有影响吗？", "¿Importa la duración del episodio?"))
band = query("""
    SELECT e.duration_band AS length, count(*) AS sessions,
           avg(f.listen_ratio) AS heard, avg(f.completed_flag) AS completion
    FROM fact_listening_session f
    JOIN dim_episode e USING (episode_key)
    GROUP BY ALL
""")
LENGTH = t("Episode length", "剧集长度", "Duración del episodio")
st.altair_chart(
    alt.Chart(band).mark_bar().encode(
        x=alt.X("length:N", sort=["<20 min", "20-40 min", "40-60 min", "60+ min"], title=LENGTH, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("completion:Q", title=COMPLETION, axis=alt.Axis(format="%")),
        color=alt.value("#5B4CDB"),
        tooltip=[alt.Tooltip("length", title=LENGTH), alt.Tooltip("sessions", title=SESSIONS),
                 alt.Tooltip("heard:Q", title=HEARD, format=".1%"), alt.Tooltip("completion:Q", title=COMPLETION, format=".1%")],
    ).properties(height=260),
    width="stretch")
