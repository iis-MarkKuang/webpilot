"""Unit tests for the single-keyword search workflow and tool-call wrapper."""

from __future__ import annotations

import csv
import json
from typing import Any

import pytest

from xhs_apify.cli import main
from xhs_apify.client import RunResult, XhsApifyClient
from xhs_apify.schema import ValidationError
from xhs_apify.workflow import (
    SEARCH_NOTES_TOOL_NAME,
    SEARCH_NOTES_TOOL_SCHEMA,
    execute_search_notes_tool,
    plan_search_workflow,
    search_notes_workflow,
)


def _make_note(nid: str, likes: int, collects: int = 10, comments: int = 5) -> dict[str, Any]:
    return {
        "action": "search",
        "record_id": nid,
        "data": {
            "id": nid,
            "title": f"北京胡同笔记 {nid}",
            "type": "normal",
            "liked_count": likes,
            "collected_count": collects,
            "comments_count": comments,
            "user": {"userid": f"u_{nid}", "nickname": f"博主_{nid}"},
            "images_list": [{"url": f"https://img.example/{nid}.jpg"}],
            "cover_image_index": 0,
        },
    }


class ScriptedSearchClient(XhsApifyClient):
    """Test double that serves scripted per-page responses without calling Apify."""

    def __init__(self, pages: dict[int, list[dict[str, Any]] | Exception], paginations: dict[int, dict[str, Any]] | None = None):
        super().__init__(mock=True)
        self.mock = False
        self._pages = pages
        self._paginations = paginations or {}
        self.requested_pages: list[int] = []
        self.requested_params: list[dict[str, Any]] = []

    def run_once(self, action: str, params: dict[str, Any], **kwargs: Any) -> RunResult:
        assert action == "search"
        page = int(params.get("page", 1))
        self.requested_pages.append(page)
        self.requested_params.append(dict(params))

        entry = self._pages.get(page, [])
        if isinstance(entry, Exception):
            raise entry

        charge = 0.0321 if entry else 0.0
        return RunResult(
            action="search",
            run_input={"action": "search", **params},
            items=entry,
            run_id=f"run_p{page}",
            status="SUCCEEDED",
            pagination=self._paginations.get(page, {}),
            is_mock=False,
            estimated_cost_usd=0.0321,
            actual_charge_usd=charge,
        )


def test_workflow_stops_immediately_on_empty_page():
    """If page 4 returns 0 notes (like page 50 returning empty), return pages 1-3 immediately."""
    client = ScriptedSearchClient(
        pages={
            1: [_make_note("n1", 500), _make_note("n2", 400)],
            2: [_make_note("n3", 300), _make_note("n4", 200)],
            3: [_make_note("n5", 100)],
            4: [],
            5: [_make_note("should_never_fetch", 9999)],
        }
    )

    res = search_notes_workflow(
        tag="北京胡同",
        sort="最多点赞",
        total_count=10000,
        page_size=20,
        client=client,
    )

    assert client.requested_pages == [1, 2, 3, 4]
    assert res.stop_reason == "empty_page"
    assert res.stopped_at_page == 4
    assert res.pages_fetched == 4
    assert res.returned_notes_count == 5
    assert [n["note_id"] for n in res.notes] == ["n1", "n2", "n3", "n4", "n5"]
    # Empty page 4 is not charged: only 3 non-empty pages charged
    assert res.actual_cost_usd == pytest.approx(3 * 0.0321, abs=1e-4)


def test_workflow_stops_on_total_count_cap_and_sorts():
    client = ScriptedSearchClient(
        pages={
            1: [_make_note("a1", 100), _make_note("a2", 500), _make_note("a3", 300)],
            2: [_make_note("a2", 500), _make_note("a4", 900), _make_note("a5", 250)],
            3: [_make_note("a6", 1000)],
        }
    )

    res = search_notes_workflow(
        tag="北京胡同",
        sort="最多点赞",
        total_count=4,
        page_size=20,
        client=client,
    )

    assert client.requested_pages == [1, 2]
    assert res.stop_reason == "reached_total_count"
    assert res.unique_notes_count == 5
    assert res.returned_notes_count == 4
    assert [n["note_id"] for n in res.notes] == ["a4", "a2", "a3", "a5"]
    assert [n["rank"] for n in res.notes] == [1, 2, 3, 4]


def test_workflow_stops_on_duplicate_only_page():
    client = ScriptedSearchClient(
        pages={
            1: [_make_note("d1", 200), _make_note("d2", 150)],
            2: [_make_note("d1", 200), _make_note("d2", 150)],
            3: [_make_note("d3", 100)],
        }
    )

    res = search_notes_workflow(
        tag="北京胡同",
        sort="综合",
        total_count=100,
        page_size=20,
        client=client,
    )

    assert client.requested_pages == [1, 2]
    assert res.stop_reason == "no_new_notes"
    assert res.returned_notes_count == 2
    assert [n["note_id"] for n in res.notes] == ["d1", "d2"]


def test_workflow_respects_budget_and_checkpoint_resume(tmp_path):
    ckpt = tmp_path / "ckpt"
    client1 = ScriptedSearchClient(
        pages={
            1: [_make_note("c1", 100)],
            2: [_make_note("c2", 200)],
            3: [_make_note("c3", 300)],
        }
    )

    res1 = search_notes_workflow(
        tag="北京胡同",
        sort="最多点赞",
        total_count=100,
        page_size=20,
        max_budget_usd=0.07,  # allows 2 pages (0.0642), blocks 3rd (0.0963)
        checkpoint_dir=ckpt,
        client=client1,
    )
    assert res1.stop_reason == "budget_limit_reached"
    assert client1.requested_pages == [1, 2]
    assert res1.returned_notes_count == 2

    # Resume with higher budget: pages 1 & 2 loaded from checkpoint, only page 3 & empty page 4 hit API
    client2 = ScriptedSearchClient(
        pages={
            3: [_make_note("c3", 300)],
            4: [],
        }
    )
    res2 = search_notes_workflow(
        tag="北京胡同",
        sort="最多点赞",
        total_count=100,
        page_size=20,
        max_budget_usd=1.0,
        checkpoint_dir=ckpt,
        client=client2,
    )
    assert client2.requested_pages == [3, 4]
    assert res2.pages_from_checkpoint == 2
    assert res2.stop_reason == "empty_page"
    assert [n["note_id"] for n in res2.notes] == ["c3", "c2", "c1"]


def test_workflow_preserves_partial_results_on_api_error():
    client = ScriptedSearchClient(
        pages={
            1: [_make_note("e1", 500)],
            2: RuntimeError("Apify quota limit reached"),
        }
    )

    res = search_notes_workflow(
        tag="北京胡同",
        sort="最多点赞",
        total_count=100,
        page_size=20,
        client=client,
    )
    assert res.stop_reason == "api_error"
    assert res.stopped_at_page == 2
    assert "quota limit" in (res.error or "")
    assert res.returned_notes_count == 1
    assert res.notes[0]["note_id"] == "e1"


def test_execute_search_notes_tool_dry_run_and_export(tmp_path):
    assert SEARCH_NOTES_TOOL_SCHEMA["function"]["name"] == SEARCH_NOTES_TOOL_NAME

    dry = execute_search_notes_tool(
        {"tag": "北京胡同", "sort": "最多点赞", "total_count": 10000, "page_size": 20, "dry_run": True}
    )
    assert dry["dry_run"] is True
    assert dry["plan"]["nominal_pages_for_total_count"] == 500
    assert dry["plan"]["nominal_cost_usd"] == pytest.approx(16.05, abs=1e-4)

    out_json = tmp_path / "out.json"
    out_csv = tmp_path / "out.csv"
    tool_res = execute_search_notes_tool(
        {
            "tag": "北京胡同",
            "sort": "最多点赞",
            "total_count": 10000,
            "page_size": 20,
            "output_json": str(out_json),
            "output_csv": str(out_csv),
        },
        mock=True,
        max_inline_notes=3,
    )
    assert tool_res["dry_run"] is False
    assert tool_res["stop_reason"] == "has_more_false"
    assert tool_res["returned_notes_count"] == 9
    assert tool_res["notes_truncated"] is True
    assert len(tool_res["notes_preview"]) == 3
    assert out_json.exists() and out_csv.exists()

    with out_csv.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
        assert len(rows) == 9

    with pytest.raises(ValidationError):
        plan_search_workflow(tag="北京胡同", total_count=0)


def test_cli_workflow_and_tool_schema(tmp_path, capsys):
    rc_schema = main(["tool-schema"])
    assert rc_schema == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["function"]["name"] == SEARCH_NOTES_TOOL_NAME

    rc_dry = main(
        ["workflow", "北京胡同", "--sort", "最多点赞", "--total-count", "10000", "--page-size", "20", "--dry-run"]
    )
    assert rc_dry == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["nominal_pages_for_total_count"] == 500
    assert plan["nominal_cost_usd"] == pytest.approx(16.05, abs=1e-4)

    out_csv = tmp_path / "wf.csv"
    rc_mock = main(
        [
            "workflow",
            "北京胡同",
            "--sort",
            "最多点赞",
            "--total-count",
            "100",
            "--page-size",
            "20",
            "--mock",
            "--output-csv",
            str(out_csv),
            "-q",
        ]
    )
    assert rc_mock == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["stop_reason"] == "has_more_false"
    assert summary["returned_notes_count"] == 9
    assert out_csv.exists()


def test_workflow_strict_match_and_duplicate_tolerance():
    exact_note = _make_note("s1", 300)
    synonym_note = {
        "action": "search",
        "record_id": "s2",
        "data": {
            "id": "s2",
            "title": "【京城秋日漫游】家门口的五道营",
            "desc": "老城区的秋天真美",
            "type": "normal",
            "liked_count": 999,
            "collected_count": 50,
            "comments_count": 10,
            "user": {"userid": "u2", "nickname": "博主2"},
            "images_list": [],
        },
    }
    desc_exact_note = {
        "action": "search",
        "record_id": "s3",
        "data": {
            "id": "s3",
            "title": "秋日漫步",
            "desc": "周末去逛了北京胡同，太舒服了",
            "type": "normal",
            "liked_count": 500,
            "collected_count": 30,
            "comments_count": 5,
            "user": {"userid": "u3", "nickname": "博主3"},
            "images_list": [],
        },
    }

    client = ScriptedSearchClient(
        pages={
            1: [exact_note, synonym_note],
            2: [exact_note, synonym_note],  # 1st duplicate-only page
            3: [desc_exact_note],           # fresh page after 1 dup page
            4: [],
        }
    )

    res = search_notes_workflow(
        tag="北京胡同",
        sort="最多点赞",
        total_count=100,
        page_size=20,
        strict_match=True,
        max_consecutive_duplicate_pages=2,
        client=client,
    )

    assert client.requested_pages == [1, 2, 3, 4]
    assert res.stop_reason == "empty_page"
    assert [n["note_id"] for n in res.notes] == ["s3", "s1"]
