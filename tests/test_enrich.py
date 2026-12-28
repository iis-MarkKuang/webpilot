"""Tests for batch note-detail enrichment (`xhs-apify enrich`)."""

import csv
import json
from pathlib import Path
from typing import Any

from xhs_apify.cli import main
from xhs_apify.client import RunResult
from xhs_apify.enrich import enrich_notes_with_details, plan_enrich_notes


class FakeDetailClient:
    def __init__(self, responses: dict[str, dict[str, Any] | Exception]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def run_once(self, action: str, params: dict[str, Any], **kwargs: Any) -> RunResult:
        assert action == "note"
        assert "max_total_charge_usd" not in kwargs or kwargs["max_total_charge_usd"] is None
        self.calls.append(dict(params))
        nid = params["note_id"]
        resp = self.responses[nid]
        if isinstance(resp, Exception):
            raise resp
        return RunResult(
            action="note",
            run_input={"action": "note", **params},
            items=[resp],
            run_id=f"run_{nid[:6]}",
            status="SUCCEEDED",
            estimated_cost_usd=0.0073,
            actual_charge_usd=0.0066,
        )


def _sample_exported_json(tmp_path: Path) -> Path:
    path = tmp_path / "search_notes.json"
    payload = {
        "metadata": {"tag": "北京胡同", "sort": "最新"},
        "notes": [
            {
                "rank": 1,
                "search_keyword": "北京胡同",
                "note_id": "696ba454000000000a02c63d",
                "title": "北京冬天最喜欢的一条citywalk路线",
                "desc": "",
                "author_nickname": "",
                "author_id": "5f93bc060000000001002e14",
                "liked_count_raw": "19000",
                "liked_count": 19000,
                "collected_count": 15000,
                "comment_count": 201,
                "note_type": "",
                "note_url": "https://www.xiaohongshu.com/explore/696ba454000000000a02c63d",
                "cover_url": "https://img.example/1.jpg",
                "image_count": 1,
                "image_urls": "https://img.example/1.jpg",
                "raw": {
                    "action": "search",
                    "record_id": "696ba454000000000a02c63d",
                    "data": {
                        "id": "696ba454000000000a02c63d",
                        "title": "北京冬天最喜欢的一条citywalk路线",
                        "author_name": "胡同漫游者",
                        "author_id": "5f93bc060000000001002e14",
                        "is_video": False,
                        "posted_at": "2026-01-17T00:00:00+00:00",
                        "like_count": 19000,
                        "collect_count": 15000,
                        "comment_count": 201,
                        "image_url": "https://img.example/1.jpg",
                        "images": [
                            "https://img.example/1.jpg",
                            "https://img.example/2.jpg",
                            "https://img.example/3.jpg",
                        ],
                    },
                },
            },
            {
                "rank": 2,
                "search_keyword": "北京胡同",
                "note_id": "68725047000000001d00c5b3",
                "title": "好想念冬天的北京胡同",
                "desc": "",
                "author_nickname": "L1iiovo",
                "author_id": "618f565d000000001000ece9",
                "liked_count_raw": "29502",
                "liked_count": 29502,
                "collected_count": 2435,
                "comment_count": 1051,
                "note_type": "normal",
                "posted_at": "2025-07-12T00:00:00+00:00",
                "note_url": "https://www.xiaohongshu.com/explore/68725047000000001d00c5b3",
                "cover_url": "https://img.example/a1.jpg",
                "image_count": 5,
                "image_urls": " | ".join(f"https://img.example/a{i}.jpg" for i in range(1, 6)),
            },
            {
                "rank": 3,
                "search_keyword": "北京胡同",
                "note_id": "6767b74a000000000901682f",
                "title": "低赞测试帖",
                "desc": "",
                "author_nickname": "普通用户",
                "author_id": "5f93bc060000000001009999",
                "liked_count_raw": "5",
                "liked_count": 5,
                "collected_count": 1,
                "comment_count": 0,
                "note_type": "normal",
                "posted_at": "2025-01-01T00:00:00+00:00",
                "note_url": "https://www.xiaohongshu.com/explore/6767b74a000000000901682f",
                "cover_url": "",
                "image_count": 0,
                "image_urls": "",
            },
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_enrich_merges_without_clobbering_and_resumes_from_checkpoint(tmp_path):
    src = _sample_exported_json(tmp_path)
    ckpt = tmp_path / "ckpt"
    out_csv = tmp_path / "out.csv"
    out_json = tmp_path / "out.json"

    fake = FakeDetailClient(
        {
            "696ba454000000000a02c63d": {
                "action": "note",
                "data": {
                    "id": "696ba454000000000a02c63d",
                    "title": "北京冬天最喜欢的一条citywalk路线",
                    "text": "从西兴隆街走到杨梅竹斜街，一路都是老城的生活气息。",
                    "posted_at": "2026-01-17T15:01:40+00:00",
                    "like_count": 19000,
                    "images": [f"https://img.example/full{i}.jpg" for i in range(1, 6)],
                },
            },
            # Detail returns empty text, zero likes, only 1 image, no author:
            # merge MUST keep search's likes=29502, author=L1iiovo, images=5!
            "68725047000000001d00c5b3": {
                "action": "note",
                "data": {
                    "id": "68725047000000001d00c5b3",
                    "title": "好想念冬天的北京胡同",
                    "text": "",
                    "posted_at": "2025-07-12T12:08:39+00:00",
                    "like_count": 0,
                    "collect_count": 0,
                    "comment_count": 1051,
                    "images": ["https://img.example/only1.jpg"],
                },
            },
        }
    )

    res = enrich_notes_with_details(
        input_path=src,
        min_likes=100,
        max_budget_usd=0.50,
        checkpoint_dir=ckpt,
        output_csv=out_csv,
        output_json=out_json,
        client=fake,
    )

    assert res.total_notes == 3
    assert res.repaired_from_raw == 1
    assert res.eligible_notes == 2
    assert res.live_fetched == 2
    assert res.newly_filled_desc == 1
    assert res.empty_desc_after_fetch == 1
    assert res.stop_reason == "completed"
    assert len(fake.calls) == 2

    note0 = res.notes[0]
    assert note0["author_nickname"] == "胡同漫游者"
    assert note0["note_type"] == "normal"
    assert note0["desc"] == "从西兴隆街走到杨梅竹斜街，一路都是老城的生活气息。"
    assert note0["posted_at"] == "2026-01-17T15:01:40+00:00"
    assert note0["image_count"] == 5

    note1 = res.notes[1]
    assert note1["author_nickname"] == "L1iiovo"
    assert note1["liked_count"] == 29502
    assert note1["image_count"] == 5
    assert note1["posted_at"] == "2025-07-12T12:08:39+00:00"

    # CSV exported with UTF-8 BOM and populated desc/posted_at
    with out_csv.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3
    assert rows[0]["author_nickname"] == "胡同漫游者"
    assert "杨梅竹斜街" in rows[0]["desc"]
    assert rows[0]["posted_at"] == "2026-01-17T15:01:40+00:00"

    # Second run against same checkpoint should make ZERO live calls
    fake_second = FakeDetailClient({})
    res2 = enrich_notes_with_details(
        input_path=src,
        min_likes=100,
        max_budget_usd=0.50,
        checkpoint_dir=ckpt,
        client=fake_second,
    )
    assert res2.live_fetched == 0
    assert res2.reused_from_checkpoint == 2
    assert len(fake_second.calls) == 0


def test_enrich_limit_zero_repairs_from_raw_locally_without_api(tmp_path):
    src = _sample_exported_json(tmp_path)
    out_csv = tmp_path / "repaired.csv"
    res = enrich_notes_with_details(
        input_path=src,
        limit=0,
        output_csv=out_csv,
    )
    assert res.repaired_from_raw == 1
    assert res.live_fetched == 0
    assert res.notes[0]["author_nickname"] == "胡同漫游者"
    assert res.notes[0]["note_type"] == "normal"
    assert res.notes[0]["image_count"] == 3
    assert res.notes[0]["posted_at"] == "2026-01-17T00:00:00+00:00"
    assert out_csv.exists()


def test_enrich_budget_cap_stops_early(tmp_path):
    src = _sample_exported_json(tmp_path)
    fake = FakeDetailClient(
        {
            "696ba454000000000a02c63d": {
                "action": "note",
                "data": {"id": "696ba454000000000a02c63d", "text": "正文1"},
            },
            "68725047000000001d00c5b3": {
                "action": "note",
                "data": {"id": "68725047000000001d00c5b3", "text": "正文2"},
            },
        }
    )
    res = enrich_notes_with_details(
        input_path=src,
        max_budget_usd=0.01,  # allows only 1 call at $0.0073
        client=fake,
    )
    assert res.live_fetched == 1
    assert res.stop_reason == "budget_limit_reached"


def test_cli_enrich_dry_run_and_mock_on_csv(tmp_path, capsys):
    csv_in = tmp_path / "notes.csv"
    csv_in.write_text(
        "rank,search_keyword,note_id,title,desc,author_nickname,author_id,liked_count_raw,liked_count,collected_count,comment_count,note_type,posted_at,note_url,cover_url,image_count,image_urls\n"
        "1,北京胡同,696ba454000000000a02c63d,胡同漫步,,测试作者,u1,100,100,20,5,normal,,https://www.xiaohongshu.com/explore/696ba454000000000a02c63d,,0,\n",
        encoding="utf-8-sig",
    )

    rc_dry = main(["enrich", str(csv_in), "--dry-run"])
    assert rc_dry == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["planned_live_calls"] == 1
    assert plan["estimated_cost_usd"] == 0.0073

    out_csv = tmp_path / "enriched.csv"
    out_json = tmp_path / "enriched.json"
    rc_mock = main(
        [
            "enrich",
            str(csv_in),
            "--mock",
            "--output-csv",
            str(out_csv),
            "--output-json",
            str(out_json),
            "-q",
        ]
    )
    assert rc_mock == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["live_fetched"] == 1
    assert summary["newly_filled_desc"] == 1
    assert out_csv.exists()
    assert out_json.exists()
