"""The agent runs SQL written by an LLM, so its guardrails get their own tests.

Every unsafe query must come back as an error message, never as data."""
import pytest

from sql_tool import MAX_ROWS, run_sql


def test_select_returns_rows():
    df, text = run_sql("SELECT count(*) AS n FROM fact_listening_session")
    assert df is not None and df.n[0] > 0
    assert '"n"' in text


def test_with_select_is_allowed():
    df, _ = run_sql("WITH t AS (SELECT top_category FROM gold_category_demand_vs_supply) SELECT * FROM t")
    assert df is not None and len(df) > 0


@pytest.mark.parametrize("sql", [
    "DELETE FROM dim_date",
    "DROP TABLE fact_listening_session",
    "INSERT INTO dim_device VALUES (99, 'x', 'y')",
    "UPDATE dim_user SET plan_name = 'Premium'",
    "CREATE TABLE t AS SELECT 1",
    "SELECT 1; DROP TABLE dim_date",                          # two statements
    "SET enable_external_access = true",                     # try to turn the safety off
    "ATTACH '/tmp/other.db' AS other",
    "COPY dim_date TO '/tmp/out.csv'",
    "SELECT * FROM read_csv('/etc/passwd')",                  # read a server file
    "SELECT * FROM read_parquet('https://example.com/x.parquet')",  # reach the network
])
def test_unsafe_sql_is_blocked(sql):
    df, text = run_sql(sql)
    assert df is None
    assert text.startswith("Error")


def test_bad_sql_returns_error_text_not_exception():
    df, text = run_sql("SELECT no_such_column FROM dim_date")
    assert df is None and text.startswith("Error")


def test_results_are_capped():
    df, text = run_sql("SELECT * FROM fact_listening_session")
    assert len(df) == MAX_ROWS
    assert "Only the first" in text
