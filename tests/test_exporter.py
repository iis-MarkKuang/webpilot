"""Unit tests for output formatters and CSV flattening."""

import csv
import io
import json
from pathlib import Path

from xhs_apify.exporter import (
    NOTE_CSV_COLUMNS,
    canonicalize_note_id,
    dedupe_and_sort_notes,
    flatten_dict,
    format_items,
    infer_format,
    normalize_search_note,
    parse_chinese_count,
    write_notes_csv,
    write_notes_json,
    write_output,
)


def test_flatten_dict_nested_and_lists():
    flat = flatten_dict(
        {
            "action": "search",
            "data": {"title": "手冲咖啡", "tags": ["咖啡", "探店"], "empty": {}},
        }
    )
    assert flat["action"] == "search"
    assert flat["data.title"] == "手冲咖啡"
    assert json.loads(flat["data.tags"]) == ["咖啡", "探店"]
    assert flat["data.empty"] == ""


def test_infer_format_from_extension():
    assert infer_format(None, None) == "summary"
    assert infer_format(Path("out.csv"), None) == "csv"
    assert infer_format(Path("out.jsonl"), None) == "jsonl"
    assert infer_format(Path("out.json"), None) == "json"
    assert infer_format(Path("out.csv"), "json") == "json"


def test_format_csv_and_bom_write(tmp_path):
    items = [
        {"record_id": "1", "data": {"title": "咖啡", "likes": 10}},
        {"record_id": "2", "data": {"title": "茶饮", "extra": "ok"}},
    ]
    csv_text = format_items(items, "csv")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[0]["data.title"] == "咖啡"
    assert rows[1]["data.extra"] == "ok"

    out_file = tmp_path / "nested" / "result.csv"
    write_output(csv_text, out_file, utf8_bom=True)
    raw_bytes = out_file.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")


def test_parse_chinese_count():
    assert parse_chinese_count(29423) == 29423
    assert parse_chinese_count("1,234") == 1234
    assert parse_chinese_count("100+") == 100
    assert parse_chinese_count("1.2万") == 12000
    assert parse_chinese_count("3千") == 3000
    assert parse_chinese_count("2.5W") == 25000
    assert parse_chinese_count("1.5亿") == 150000000
    assert parse_chinese_count(None) == 0
    assert parse_chinese_count("") == 0


def test_normalize_dedupe_sort_and_export_live_shape(tmp_path):
    items = [
        {
            "action": "search",
            "record_id": "id_low",
            "data": {
                "id": "id_low",
                "title": None,
                "desc": "第一行胡同描述\n第二行",
                "type": "normal",
                "liked_count": "1.2万",
                "collected_count": 300,
                "comments_count": 45,
                "user": {"userid": "u1", "nickname": "博主甲"},
                "images_list": [{"url": "https://img.example/low.jpg"}],
                "cover_image_index": 0,
            },
        },
        {
            "action": "search",
            "record_id": "id_high",
            "data": {
                "id": "id_high",
                "title": "好想念冬天的北京胡同",
                "type": "normal",
                "liked_count": 29423,
                "collected_count": 2425,
                "comments_count": 1051,
                "user": {"userid": "u2", "nickname": "L1iiovo"},
                "images_list": [
                    {
                        "url": "https://img.example/preview.jpg",
                        "url_size_large": "https://img.example/large.jpg",
                    },
                    {
                        "url": "https://img.example/second.jpg",
                        "url_size_large": "https://img.example/second_large.jpg",
                    },
                ],
                "cover_image_index": 0,
            },
        },
        # Duplicate of id_low with lower count should be deduplicated
        {
            "action": "search",
            "record_id": "id_low",
            "data": {
                "id": "id_low",
                "title": "重复项",
                "type": "normal",
                "liked_count": 100,
                "collected_count": 10,
                "comments_count": 1,
                "user": {"userid": "u1", "nickname": "博主甲"},
                "images_list": [],
            },
        },
    ]

    norm_first = normalize_search_note(items[0])
    assert norm_first["title"] == "第一行胡同描述"
    assert norm_first["desc"] == "第一行胡同描述\n第二行"
    assert norm_first["author_id"] == "u1"
    assert norm_first["liked_count"] == 12000
    assert norm_first["note_url"] == "https://www.xiaohongshu.com/explore/id_low"
    assert norm_first["image_count"] == 1
    assert norm_first["image_urls"] == "https://img.example/low.jpg"

    ranked = dedupe_and_sort_notes(items, limit=2, include_raw=True)
    assert len(ranked) == 2
    assert ranked[0]["rank"] == 1
    assert ranked[0]["note_id"] == "id_high"
    assert ranked[0]["cover_url"] == "https://img.example/large.jpg"
    assert ranked[0]["image_count"] == 2
    assert ranked[0]["image_urls"] == "https://img.example/large.jpg | https://img.example/second_large.jpg"
    assert ranked[1]["rank"] == 2
    assert ranked[1]["note_id"] == "id_low"
    assert "raw" in ranked[0]

    csv_path = tmp_path / "top.csv"
    json_path = tmp_path / "top.json"
    write_notes_csv(ranked, csv_path)
    write_notes_json(ranked, json_path, metadata={"keyword": "北京胡同"})

    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == NOTE_CSV_COLUMNS
        assert NOTE_CSV_COLUMNS[-2:] == ("image_count", "image_urls")
        rows = list(reader)
        assert len(rows) == 2
        assert rows[0]["rank"] == "1"
        assert rows[0]["liked_count"] == "29423"
        assert rows[0]["image_count"] == "2"
        assert rows[0]["image_urls"] == "https://img.example/large.jpg | https://img.example/second_large.jpg"
        assert rows[1]["desc"] == "第一行胡同描述\n第二行"
        assert rows[1]["liked_count_raw"] == "1.2万"
        assert rows[1]["liked_count"] == "12000"

    saved_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved_json["metadata"]["keyword"] == "北京胡同"
    assert len(saved_json["notes"]) == 2


def test_canonicalize_and_dedupe_multisource_and_same_author_reposts():
    primary_id = "6aef05b30000000019003abe"
    secondary_id = "6aef05b3000000021900bf84"
    assert canonicalize_note_id(secondary_id) == primary_id
    assert canonicalize_note_id(primary_id) == primary_id

    items = [
        # Secondary-source copy appears first with slightly higher count, primary must win
        {
            "search_keyword": "北京胡同",
            "note_id": secondary_id,
            "title": "城南旧事🍁",
            "desc": "同一篇帖子",
            "author_id": "author_a",
            "liked_count": 2089,
            "collected_count": 581,
            "comment_count": 50,
            "cover_url": "http://sns-na-i1.xhscdn.com/notes_pre_post/abc",
        },
        {
            "search_keyword": "北京胡同打卡",
            "note_id": primary_id,
            "title": "城南旧事🍁",
            "desc": "同一篇帖子",
            "author_id": "author_a",
            "liked_count": 2088,
            "collected_count": 581,
            "comment_count": 50,
            "cover_url": "https://sns-note-i2.xhscdn.com/notes_pre_post/abc",
        },
        # Same-author exact repost (different timestamps/IDs, lower likes)
        {
            "search_keyword": "北京胡同",
            "note_id": "6873754100000000230075b5",
            "title": "重发标题",
            "desc": "完全一样的文案",
            "author_id": "author_b",
            "liked_count": 486,
        },
        {
            "search_keyword": "北京胡同",
            "note_id": "6a32c228000000002102388a",
            "title": "重发标题",
            "desc": "完全一样的文案",
            "author_id": "author_b",
            "liked_count": 287,
        },
    ]

    multisource_only = dedupe_and_sort_notes(items, dedupe_multisource=True, dedupe_same_author_content=False)
    assert [n["note_id"] for n in multisource_only] == [
        primary_id,
        "6873754100000000230075b5",
        "6a32c228000000002102388a",
    ]

    strict_clean = dedupe_and_sort_notes(items, dedupe_multisource=True, dedupe_same_author_content=True)
    assert [n["note_id"] for n in strict_clean] == [
        primary_id,
        "6873754100000000230075b5",
    ]
    assert [n["rank"] for n in strict_clean] == [1, 2]


def test_normalize_new_flat_everyinfra_search_schema():
    items = [
        {
            "action": "search",
            "record_id": "68725047000000001d00c5b3",
            "data": {
                "id": "68725047000000001d00c5b3",
                "url": "https://www.xiaohongshu.com/explore/68725047000000001d00c5b3?xsec_token=abc",
                "title": "好想念冬天的北京胡同",
                "like_count": 29502,
                "collect_count": 2435,
                "comment_count": 1051,
                "posted_at": "2025-08-07T00:00:00+00:00",
                "image_url": "https://img.example/1.jpg",
                "images": [
                    "https://img.example/1.jpg",
                    "https://img.example/2.jpg",
                    "https://img.example/3.jpg",
                ],
                "author_name": "L1iiovo",
                "author_id": "618f565d000000001000ece9",
                "is_video": False,
            },
        },
        {
            "action": "search",
            "record_id": "69315636000000000d03b5b8",
            "data": {
                "id": "69315636000000000d03b5b8",
                "url": "https://www.xiaohongshu.com/explore/69315636000000000d03b5b8",
                "title": "探访北京胡同平房",
                "like_count": 225288,
                "collect_count": 22313,
                "comment_count": 9600,
                "posted_at": "2026-04-11T00:00:00+00:00",
                "image_url": "https://img.example/v1.jpg",
                "images": ["https://img.example/v1.jpg"],
                "author_name": "小暖的养老生活",
                "author_id": "5f93bc060000000001002e14",
                "is_video": True,
            },
        },
    ]

    norm_img = normalize_search_note(items[0])
    assert norm_img["author_nickname"] == "L1iiovo"
    assert norm_img["author_id"] == "618f565d000000001000ece9"
    assert norm_img["note_type"] == "normal"
    assert norm_img["posted_at"] == "2025-08-07T00:00:00+00:00"
    assert norm_img["image_count"] == 3
    assert norm_img["image_urls"] == "https://img.example/1.jpg | https://img.example/2.jpg | https://img.example/3.jpg"
    assert norm_img["desc"] == ""

    norm_vid = normalize_search_note(items[1])
    assert norm_vid["author_nickname"] == "小暖的养老生活"
    assert norm_vid["note_type"] == "video"
    assert norm_vid["posted_at"] == "2026-04-11T00:00:00+00:00"
    assert norm_vid["image_count"] == 1


