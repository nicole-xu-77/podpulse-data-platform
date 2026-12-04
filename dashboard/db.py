"""Shared DuckDB access for every dashboard page (read-only, cached)."""
import os
from pathlib import Path

import duckdb
import streamlit as st

DB_PATH = Path(os.environ.get("DUCKDB_PATH", Path(__file__).resolve().parent / "data" / "podpulse.duckdb"))


@st.cache_resource
def connection():
    # read-only, and no access to other files or the network: the AI agent page runs SQL it did not
    # write itself on this same connection (DuckDB allows only one configuration per database file)
    return duckdb.connect(str(DB_PATH), read_only=True,
                          config={"enable_external_access": False, "lock_configuration": True})


@st.cache_data(show_spinner=False)
def query(sql: str, params: tuple = ()):
    """Run a read-only SQL query and return a pandas DataFrame (results cached per sql + params)."""
    cur = connection().cursor()                 # one cursor per call: safe across Streamlit threads
    return cur.execute(sql, list(params)).df()


def has_table(name: str) -> bool:
    return bool(query("SELECT count(*) AS n FROM information_schema.tables WHERE table_name = ?", (name,)).n[0])


PLAN_ORDER = ["Free", "Plus", "Premium"]
PLAN_COLORS = ["#9AA5B1", "#5B8DEF", "#5B4CDB"]          # Free grey, Plus blue, Premium purple
PAIR_COLORS = ["#5B4CDB", "#F2A541"]                     # demand (purple) vs. supply (amber)


def note(text: str):
    """Small grey caption used for data notes under charts."""
    st.caption(text)
