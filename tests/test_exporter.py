"""Unit tests for output formatters and CSV flattening."""

import csv
import io
import json
from pathlib import Path

from xhs_apify.exporter import flatten_dict, format_items, infer_format, write_output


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
