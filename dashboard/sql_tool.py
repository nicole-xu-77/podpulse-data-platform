"""The agent's only tool: run one read-only SELECT on the DuckDB warehouse.

Kept in its own file (not in views/agent.py) so the safety rules can be unit-tested in CI
without starting the Streamlit page or calling the Claude API.
"""
import duckdb
import pandas as pd

from db import connection

MAX_ROWS = 200            # rows returned to Claude per query


def run_sql(sql: str) -> tuple[pd.DataFrame | None, str]:
    """Run one SELECT statement; return (dataframe, text for Claude). Errors go back to Claude as text
    so it can fix its query.

    Safety layers:
      1. the connection (db.py) is read-only, with file and network access switched off;
      2. exactly one statement, and it must be a SELECT (WITH ... SELECT counts as SELECT);
      3. results are capped at MAX_ROWS rows.
    """
    con = connection().cursor()
    try:
        statements = con.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            return None, "Error: only a single SELECT (or WITH ... SELECT) statement is allowed."
        df = con.execute(f"SELECT * FROM ({sql.strip().rstrip(';')}) AS q LIMIT {MAX_ROWS + 1}").df()
    except Exception as e:                       # syntax errors, unknown columns, blocked functions ...
        return None, f"Error: {e}"
    truncated = len(df) > MAX_ROWS
    df = df.head(MAX_ROWS)
    text = df.to_json(orient="records", date_format="iso", default_handler=str)
    if truncated:
        text += f"\n(Only the first {MAX_ROWS} rows are shown.)"
    return df, text
