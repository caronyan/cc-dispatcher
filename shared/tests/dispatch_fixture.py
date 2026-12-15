"""Dispatch table shared by the panel and CLI tests."""
from pathlib import Path

TABLE_FIXTURE = Path(__file__).resolve().parents[2] / "herdr" / "tests" / "fixtures" / "dispatch.json"
