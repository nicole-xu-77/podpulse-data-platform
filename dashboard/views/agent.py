"""Ask the data: a Claude agent that answers questions by writing SQL against the DuckDB warehouse.

How it works
  1. The visitor asks a question in plain English.
  2. Claude (Haiku 5.5) gets the table schema and one tool, run_sql. It writes a SELECT query,
     we run it on the read-only DuckDB file and send the rows back; it may do this a few times.
  3. Claude answers in words, and the page shows every SQL query it ran so the answer can be checked.

Guards (the link is public, and every question costs API money)
  * at most 10 questions per visitor session (MAX_QUESTIONS), plus a monthly spend limit set in the Anthropic Console;
  * SQL goes through sql_tool.run_sql: read-only connection with file and network access off,
    one SELECT / WITH statement only, results capped at 200 rows.
The API key is read from Streamlit secrets (ANTHROPIC_API_KEY) or the environment, never from the code.
"""
import json
import os

import streamlit as st

from db import query
from i18n import lang, t
from sql_tool import MAX_ROWS, run_sql

MODEL = "claude-haiku-5-5"
MAX_QUESTIONS = 10        # per visitor session
MAX_TOOL_ROUNDS = 6       # SQL calls Claude may make for one question

# Short notes on what the tables mean; the column list itself is read from the database below.
TABLE_NOTES = """
Star schema (one row per listening session in the fact table):
- fact_listening_session: session_id, date_key -> dim_date, user_key -> dim_user, episode_key -> dim_episode,
  device_key -> dim_device, start_hour (0-23), listened_seconds, episode_duration_sec,
  completed_flag (1 = finished the episode), listen_ratio (share of the episode heard, 0-1).
- dim_user is SCD Type 2: one row per user per plan version (plan_name Free / Plus / Premium).
  fact.user_key points at the version that was valid on the session date, so grouping fact rows by
  dim_user.plan_name gives "the plan the user had at the time". Use is_current = 1 for today's plan.
- dim_episode: episode and show details (show_title, show_language, duration_band, publisher_country).
- dim_category + bridge_episode_category: an episode can be in several top categories; when splitting
  listening across categories, multiply by bridge_episode_category.allocation_weight (weights sum to 1).
- dim_date: full_date, month_label (e.g. 2026-09), iso_week, day_name, is_weekend.
- dim_device: device_type (mobile, desktop, tablet, smart_speaker), device_class.
Ready-made results:
- gold_category_demand_vs_supply: per top category, share of PodPulse listening hours (pp_hours_share)
  vs. share of newly published episodes in the live Podcast Index snapshot (api_supply_share).
  Shares are fractions (0.152 = 15.2%). 'Other' has no supply share (NULL).
  Note: pp_hours_share counts a session fully in every top category of its show. For "a category's share of
  listening", prefer the bridge-weighted figure (sum(listened_seconds * allocation_weight) / total listened_seconds),
  which is what the dashboard's Demand vs. supply page shows; use api_supply_share for the market side.
- gold_language_engagement_vs_supply: the same idea per show language.
Graph results computed in Neo4j:
- graph_recommendations: top 10 recommended episodes per user_id (rank 1 = best), collaborative filtering.
- graph_show_overlap: for each show_id, the 10 shows that share most of its audience.
- graph_category_overlap: for every pair of top categories, how many listeners they share.
The listening data is synthetic (776 users, Aug-Oct 2026); the market supply data is real.
"""

SYSTEM_PROMPT = """You are the data analyst for PodPulse, a podcast analytics platform.
Answer the user's question using the DuckDB database described below. Always get numbers by calling
the run_sql tool; never guess or invent figures. Use DuckDB SQL, one SELECT (or WITH ... SELECT)
statement per call. Round percentages to one decimal place in your answer.
Keep the final answer short: two to five sentences, or a small markdown table when that is clearer.
If the question cannot be answered from this data, say so briefly and suggest a question that can be.
Write the final answer in {language}. Keep SQL, table and column names, and data values such as category,
show and episode names exactly as they appear in the data (the data is in English).

{notes}

Columns of every table:
{schema}
"""

TOOLS = [{
    "name": "run_sql",
    "description": "Run one read-only DuckDB SELECT query on the PodPulse database and get the rows back "
                   f"as JSON (at most {MAX_ROWS} rows).",
    "input_schema": {
        "type": "object",
        "properties": {"sql": {"type": "string", "description": "A single SELECT or WITH ... SELECT statement."}},
        "required": ["sql"],
    },
}]

ANSWER_LANGUAGE = {"en": "English", "zh": "Simplified Chinese", "es": "Spanish"}

EXAMPLES = {
    "en": ["Which category is most under-supplied compared with how much people listen to it?",
           "How did completion rates change for users after they upgraded to Premium?",
           "Which hour of the day has the most listening on weekends?",
           "What are the top 5 shows by listening hours among Plus users?"],
    "zh": ["和收听量相比，哪个分类的内容供给最不足？",
           "用户升级到 Premium 之后，完播率有什么变化？",
           "周末哪个小时的收听最多？",
           "Plus 用户收听时长最高的 5 个节目是哪些？"],
    "es": ["¿Qué categoría tiene menos oferta en comparación con lo que la gente escucha?",
           "¿Cómo cambió la tasa de finalización de los usuarios después de pasar a Premium?",
           "¿A qué hora del día se escucha más los fines de semana?",
           "¿Cuáles son los 5 programas con más horas de escucha entre los usuarios Plus?"],
}


# ---------- SQL tool: run_sql lives in sql_tool.py (unit-tested in CI) ----------

@st.cache_data(show_spinner=False)
def schema_text() -> str:
    cols = query("""SELECT table_name, string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position) AS cols
                    FROM information_schema.columns WHERE table_name <> 'export_info'
                    GROUP BY table_name ORDER BY table_name""")
    return "\n".join(f"- {r.table_name}: {r.cols}" for r in cols.itertuples())


# ---------- Claude ----------

def api_key() -> str | None:
    try:
        key = st.secrets.get("ANTHROPIC_API_KEY")
    except Exception:                            # no secrets.toml at all (e.g. local run)
        key = None
    return key or os.environ.get("ANTHROPIC_API_KEY")


@st.cache_resource
def client(key: str):
    import anthropic
    return anthropic.Anthropic(api_key=key)


def ask(question: str, history: list[dict], key: str) -> tuple[str, list[dict]]:
    """Run the agent loop for one question. Returns the answer and the SQL steps it took."""
    system = SYSTEM_PROMPT.format(notes=TABLE_NOTES, schema=schema_text(), language=ANSWER_LANGUAGE[lang()])
    # earlier questions and answers (text only) give follow-up questions some context
    messages = [m for turn in history for m in (
        {"role": "user", "content": turn["question"]},
        {"role": "assistant", "content": turn["answer"]},
    )][-8:]
    messages.append({"role": "user", "content": question})
    steps = []

    for _ in range(MAX_TOOL_ROUNDS + 1):
        response = client(key).messages.create(
            model=MODEL, max_tokens=1500, system=system, tools=TOOLS, messages=messages,
        )
        if response.stop_reason != "tool_use":
            answer = "".join(b.text for b in response.content if b.type == "text").strip()
            return answer or t("Sorry, I could not produce an answer.", "抱歉，没能生成回答。", "Lo siento, no pude generar una respuesta."), steps

        messages.append({"role": "assistant", "content": response.content})
        results = []
        for block in response.content:
            if block.type == "tool_use" and block.name == "run_sql":
                sql = block.input.get("sql", "")
                df, text = run_sql(sql)
                steps.append({"sql": sql, "df": df, "error": None if df is not None else text})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": text,
                                "is_error": df is None})
        messages.append({"role": "user", "content": results})

    return t("Sorry, that question needed too many queries. Try asking something more specific.",
             "抱歉，这个问题需要查询太多次。换一个更具体的问题试试。",
             "Lo siento, esa pregunta necesitaba demasiadas consultas. Prueba con algo más concreto."), steps


# ---------- page ----------

def show_steps(steps: list[dict]):
    if not steps:
        return
    n = len(steps)
    with st.expander(t(f"SQL used ({n} {'query' if n == 1 else 'queries'})", f"用到的 SQL（{n} 条）",
                       f"SQL utilizado ({n} {'consulta' if n == 1 else 'consultas'})")):
        for i, s in enumerate(steps, 1):
            st.code(s["sql"], language="sql")
            if s["df"] is not None:
                st.dataframe(s["df"], width="stretch", hide_index=True, height=min(35 * (len(s["df"]) + 1) + 3, 250))
            else:
                st.caption(s["error"])


st.title(t("Ask the data", "数据问答", "Pregunta a los datos"))
st.write(t("Ask a question in plain English. A Claude agent writes SQL against the same warehouse the other pages "
           "use, runs it, and answers. Every query it ran is shown under the answer, so you can check the numbers.",
           "用中文直接提问。Claude 智能体会针对其他页面用的同一个数据仓库编写 SQL、运行查询并回答。"
           "它运行过的每条查询都会显示在回答下方，方便你核对数字。",
           "Haz una pregunta en español. Un agente de Claude escribe SQL sobre el mismo almacén que usan las demás "
           "páginas, lo ejecuta y responde. Cada consulta que ejecutó aparece debajo de la respuesta para que "
           "puedas comprobar las cifras."))

key = api_key()
if not key:
    st.info(t("The agent is not configured: add ANTHROPIC_API_KEY to the app's Streamlit secrets "
              "(or set it as an environment variable when running locally).",
              "智能体尚未配置：请在 app 的 Streamlit Secrets 中添加 ANTHROPIC_API_KEY"
              "（本地运行时也可以设为环境变量）。",
              "El agente no está configurado: añade ANTHROPIC_API_KEY a los secretos de Streamlit de la app "
              "(o defínela como variable de entorno al ejecutarla en local)."))
    st.stop()

if "agent_history" not in st.session_state:
    st.session_state.agent_history = []
history = st.session_state.agent_history
remaining = MAX_QUESTIONS - len(history)

for turn in history:
    with st.chat_message("user"):
        st.write(turn["question"])
    with st.chat_message("assistant"):
        st.markdown(turn["answer"])
        show_steps(turn["steps"])

if not history:
    st.caption(t("Try one of these:", "试试这些问题：", "Prueba con una de estas:"))
    cols = st.columns(2)
    for i, example in enumerate(EXAMPLES[lang()]):
        if cols[i % 2].button(example, key=f"ex_{lang()}_{i}", width="stretch"):
            st.session_state.pending_question = example
            st.rerun()

if remaining <= 0:
    st.warning(t(f"You have used all {MAX_QUESTIONS} questions for this session. Thanks for trying it!",
                 f"本次会话的 {MAX_QUESTIONS} 个问题已经用完，感谢试用！",
                 f"Ya usaste las {MAX_QUESTIONS} preguntas de esta sesión. ¡Gracias por probarlo!"))
    st.stop()

typed = st.chat_input(t(f"Ask about listening, plans, categories, shows ... ({remaining} questions left)",
                        f"可以问收听、套餐、分类、节目……（还剩 {remaining} 个问题）",
                        f"Pregunta sobre escucha, planes, categorías, programas... (quedan {remaining} preguntas)"))
question = typed or st.session_state.pop("pending_question", None)

if question:
    with st.chat_message("user"):
        st.write(question)
    with st.chat_message("assistant"):
        with st.spinner(t("Querying the warehouse ...", "正在查询数据仓库……", "Consultando el almacén...")):
            try:
                answer, steps = ask(question, history, key)
            except Exception as e:
                st.error(t(f"The agent could not answer right now ({type(e).__name__}). Please try again later.",
                           f"智能体暂时无法回答（{type(e).__name__}），请稍后再试。",
                           f"El agente no pudo responder ahora ({type(e).__name__}). Inténtalo más tarde."))
                st.stop()
        st.markdown(answer)
        show_steps(steps)
    history.append({"question": question, "answer": answer, "steps": steps})
    st.rerun()                                   # refresh the counter in the input box
