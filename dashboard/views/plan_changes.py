import altair as alt
import pandas as pd
import streamlit as st

from db import PLAN_COLORS, PLAN_ORDER, note, query
from i18n import t

st.title(t("Plan changes: before and after (SCD Type 2)", "套餐变更前后对比（SCD Type 2）",
           "Cambios de plan: antes y después (SCD tipo 2)"))
st.write(t("When a user changes subscription plan, the warehouse does not overwrite the old plan. It closes the old "
           "version and opens a new one, and every listening session points to the version that was valid when it "
           "happened. That is what makes before-and-after comparisons like these possible.",
           "用户更换订阅套餐时，数据仓库不会直接覆盖旧套餐，而是把旧版本关闭、新开一个版本；"
           "每次收听都指向发生时有效的那个版本。正因为这样，才能做下面这种前后对比。",
           "Cuando un usuario cambia de plan, el almacén no sobrescribe el plan anterior: cierra la versión antigua "
           "y abre una nueva, y cada sesión de escucha apunta a la versión vigente en ese momento. "
           "Eso es lo que permite comparar el antes y el después."))

summary = query("""
    SELECT u.user_id,
           max(CASE WHEN u.is_current = 0 THEN u.plan_name END) AS old_plan,
           max(CASE WHEN u.is_current = 1 THEN u.plan_name END) AS new_plan,
           max(CASE WHEN u.is_current = 1 THEN u.valid_from END) AS changed_at,
           count(CASE WHEN u.is_current = 0 THEN 1 END) AS sessions_before,
           count(CASE WHEN u.is_current = 1 THEN 1 END) AS sessions_after,
           avg(CASE WHEN u.is_current = 0 THEN f.completed_flag END) AS completion_before,
           avg(CASE WHEN u.is_current = 1 THEN f.completed_flag END) AS completion_after,
           avg(CASE WHEN u.is_current = 0 THEN f.listened_seconds END) / 60 AS minutes_before,
           avg(CASE WHEN u.is_current = 1 THEN f.listened_seconds END) / 60 AS minutes_after
    FROM fact_listening_session f
    JOIN dim_user u USING (user_key)
    WHERE u.user_id IN (SELECT user_id FROM dim_user GROUP BY user_id HAVING count(*) > 1)
    GROUP BY u.user_id
    ORDER BY u.user_id
""")
UP, DOWN = t("Upgrade", "升级", "Mejora"), t("Downgrade", "降级", "Rebaja")
BEFORE, AFTER = t("Before", "变更前", "Antes"), t("After", "变更后", "Después")
rank = {"Free": 0, "Plus": 1, "Premium": 2}
summary["change"] = [(UP if rank[n] > rank[o] else DOWN) for o, n in zip(summary.old_plan, summary.new_plan)]

st.subheader(t(f"The {len(summary)} users who changed plan", f"更换过套餐的 {len(summary)} 位用户",
               f"Los {len(summary)} usuarios que cambiaron de plan"))
show = summary.assign(
    changed_on=pd.to_datetime(summary.changed_at).dt.date,
    cb=(summary.completion_before * 100).round(1),
    ca=(summary.completion_after * 100).round(1),
    mb=summary.minutes_before.round(1),
    ma=summary.minutes_after.round(1),
)[["user_id", "old_plan", "new_plan", "change", "changed_on", "sessions_before", "sessions_after", "cb", "ca", "mb", "ma"]]
st.dataframe(show.rename(columns={
    "old_plan": t("old plan", "原套餐", "plan anterior"), "new_plan": t("new plan", "新套餐", "plan nuevo"),
    "change": t("change", "变化", "cambio"), "changed_on": t("changed on", "变更日期", "fecha del cambio"),
    "sessions_before": t("sessions before", "变更前收听次数", "sesiones antes"),
    "sessions_after": t("sessions after", "变更后收听次数", "sesiones después"),
    "cb": t("completion before %", "变更前完播率 %", "finalización antes %"),
    "ca": t("completion after %", "变更后完播率 %", "finalización después %"),
    "mb": t("avg minutes before", "变更前平均分钟", "minutos medios antes"),
    "ma": t("avg minutes after", "变更后平均分钟", "minutos medios después"),
}), hide_index=True, width="stretch")

COMPLETION = t("Completion rate", "完播率", "Tasa de finalización")
slope = summary.melt(id_vars=["user_id", "change"], value_vars=["completion_before", "completion_after"],
                     var_name="period", value_name="completion")
slope["period"] = slope.period.map({"completion_before": BEFORE, "completion_after": AFTER})
slope["user"] = slope.user_id.astype(str)
st.altair_chart(
    alt.Chart(slope).mark_line(point=True).encode(
        x=alt.X("period:N", sort=[BEFORE, AFTER], title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("completion:Q", title=COMPLETION, axis=alt.Axis(format="%")),
        color=alt.Color("change:N", title=None, scale=alt.Scale(domain=[UP, DOWN], range=["#5B4CDB", "#E4572E"])),
        detail="user:N",
        tooltip=[alt.Tooltip("user", title=t("User", "用户", "Usuario")), alt.Tooltip("change", title=t("Change", "变化", "Cambio")),
                 alt.Tooltip("completion:Q", title=COMPLETION, format=".1%")],
    ).properties(height=320, title=t("Completion rate before vs. after the change, one line per user",
                                     "变更前后的完播率对比（每条线代表一位用户）",
                                     "Tasa de finalización antes y después del cambio, una línea por usuario")),
    width="stretch")

st.subheader(t("One user's history", "单个用户的历史", "Historial de un usuario"))
ids = summary.user_id.tolist()
plans = summary.set_index("user_id")
uid = st.selectbox(t("User", "用户", "Usuario"), ids, index=ids.index(10014) if 10014 in ids else 0,
                   format_func=lambda u: f"{u}  ({plans.loc[u, 'old_plan']} → {plans.loc[u, 'new_plan']})")

versions = query("""
    SELECT user_key, user_id, plan_name, plan_price_usd, valid_from, valid_to, is_current
    FROM dim_user WHERE user_id = ? ORDER BY valid_from
""", (int(uid),))
st.markdown(t("**Rows in `dim_user` for this user** (one row per plan version):",
              "**该用户在 `dim_user` 中的记录**（每个套餐版本一行）：",
              "**Filas de este usuario en `dim_user`** (una fila por versión del plan):"))
st.dataframe(versions, hide_index=True, width="stretch")

weekly = query("""
    SELECT date_trunc('week', f.session_start_ts) AS week, u.plan_name AS plan,
           count(*) AS sessions, avg(f.completed_flag) AS completion
    FROM fact_listening_session f
    JOIN dim_user u USING (user_key)
    WHERE u.user_id = ?
    GROUP BY ALL
    ORDER BY week
""", (int(uid),))
change_at = versions.loc[versions.is_current == 1, "valid_from"].iloc[0]
SESSIONS = t("Sessions", "收听次数", "Sesiones")
bars = alt.Chart(weekly).mark_bar().encode(
    x=alt.X("week:T", title=t("Week", "周", "Semana")),
    y=alt.Y("sessions:Q", title=SESSIONS),
    color=alt.Color("plan:N", title=t("Plan version", "套餐版本", "Versión del plan"),
                    scale=alt.Scale(domain=PLAN_ORDER, range=PLAN_COLORS)),
    tooltip=[alt.Tooltip("week:T", title=t("Week", "周", "Semana"), format="%Y-%m-%d"),
             alt.Tooltip("plan", title=t("Plan", "套餐", "Plan")), alt.Tooltip("sessions", title=SESSIONS),
             alt.Tooltip("completion:Q", title=COMPLETION, format=".0%")],
)
rule = alt.Chart(pd.DataFrame({"t": [change_at]})).mark_rule(strokeDash=[4, 4]).encode(x="t:T")
st.altair_chart((bars + rule).properties(height=280), width="stretch")
note(t("Bars are coloured by the plan version each session was linked to when the fact table was loaded "
       "(a point-in-time join on valid_from <= session start < valid_to). The dashed line is the plan change.",
       "柱子的颜色表示加载事实表时每次收听关联到的套餐版本"
       "（按时间点关联：valid_from <= 收听开始时间 < valid_to）。虚线是套餐变更的时间。",
       "Las barras se colorean según la versión del plan a la que se vinculó cada sesión al cargar la tabla de hechos "
       "(unión por momento: valid_from <= inicio de la sesión < valid_to). La línea discontinua marca el cambio de plan."))

st.info(t("These 8 plan changes are simulated CDC events on synthetic data, so the differences show what the "
          "warehouse can answer, not a real effect of changing plans.",
          "这 8 次套餐变更是在模拟数据上模拟的 CDC 事件，所以这里的差异只是展示数据仓库能回答什么问题，"
          "并不代表更换套餐的真实效果。",
          "Estos 8 cambios de plan son eventos CDC simulados sobre datos sintéticos, así que las diferencias muestran "
          "lo que el almacén puede responder, no un efecto real de cambiar de plan."))
