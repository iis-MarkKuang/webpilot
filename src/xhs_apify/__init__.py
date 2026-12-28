"""Reusable Python client and CLI for the EveryInfra Xiaohongshu Apify Actor."""

from .client import MissingTokenError, RunResult, XhsApifyClient
from .enrich import (
    EnrichProgress,
    EnrichResult,
    enrich_notes_with_details,
    plan_enrich_notes,
)
from .exporter import (
    NOTE_CSV_COLUMNS,
    canonicalize_note_id,
    dedupe_and_sort_notes,
    normalize_search_note,
    parse_chinese_count,
    write_notes_csv,
    write_notes_json,
)
from .schema import DEFAULT_ACTOR_ID, ESTIMATED_COST_USD, ValidationError, build_run_input
from .workflow import (
    SEARCH_NOTES_TOOL_NAME,
    SEARCH_NOTES_TOOL_SCHEMA,
    ExpandedKeyword,
    PageProgress,
    SearchWorkflowResult,
    execute_search_notes_tool,
    expand_keywords_by_heat,
    plan_search_workflow,
    search_notes_workflow,
)

__all__ = [
    "DEFAULT_ACTOR_ID",
    "ESTIMATED_COST_USD",
    "NOTE_CSV_COLUMNS",
    "SEARCH_NOTES_TOOL_NAME",
    "SEARCH_NOTES_TOOL_SCHEMA",
    "EnrichProgress",
    "EnrichResult",
    "ExpandedKeyword",
    "MissingTokenError",
    "PageProgress",
    "RunResult",
    "SearchWorkflowResult",
    "ValidationError",
    "XhsApifyClient",
    "build_run_input",
    "canonicalize_note_id",
    "dedupe_and_sort_notes",
    "enrich_notes_with_details",
    "execute_search_notes_tool",
    "expand_keywords_by_heat",
    "normalize_search_note",
    "parse_chinese_count",
    "plan_enrich_notes",
    "plan_search_workflow",
    "search_notes_workflow",
    "write_notes_csv",
    "write_notes_json",
]
