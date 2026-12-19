"""Reusable Python client and CLI for the EveryInfra Xiaohongshu Apify Actor."""

from .client import MissingTokenError, RunResult, XhsApifyClient
from .exporter import (
    NOTE_CSV_COLUMNS,
    dedupe_and_sort_notes,
    normalize_search_note,
    parse_chinese_count,
    write_notes_csv,
    write_notes_json,
)
from .schema import DEFAULT_ACTOR_ID, ESTIMATED_COST_USD, ValidationError, build_run_input

__all__ = [
    "DEFAULT_ACTOR_ID",
    "ESTIMATED_COST_USD",
    "NOTE_CSV_COLUMNS",
    "MissingTokenError",
    "RunResult",
    "ValidationError",
    "XhsApifyClient",
    "build_run_input",
    "dedupe_and_sort_notes",
    "normalize_search_note",
    "parse_chinese_count",
    "write_notes_csv",
    "write_notes_json",
]
