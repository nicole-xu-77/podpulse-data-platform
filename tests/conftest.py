"""Make the dashboard modules (db.py, sql_tool.py) importable from the tests."""
import sys
from pathlib import Path

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard"
sys.path.insert(0, str(DASHBOARD))
