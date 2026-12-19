"""End-to-end CLI tests (dry-run, mock, export, error handling)."""

import json

from xhs_apify.cli import main


def test_cli_actions_command(capsys):
    rc = main(["actions"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "search" in out
    assert "product-review" in out


def test_cli_dry_run_search(capsys):
    rc = main(["search", "coffee", "--sort", "最多点赞", "--max-pages", "2", "--dry-run"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_input"] == {
        "action": "search",
        "keyword": "coffee",
        "page": 1,
        "page_size": 20,
        "sort": "最多点赞",
        "note_type": "不限",
        "note_range": "不限",
        "note_time": "不限",
    }
    assert payload["max_pages"] == 2
    assert payload["estimated_max_cost_usd"] == 0.0642


def test_cli_mock_export_csv(tmp_path, capsys):
    out_csv = tmp_path / "coffee.csv"
    rc = main(["search", "coffee", "--mock", "--max-pages", "2", "-o", str(out_csv), "--bom"])
    assert rc == 0
    assert out_csv.exists()
    text = out_csv.read_text(encoding="utf-8-sig")
    assert "coffee" in text
    assert "[Mock P2]" in text
    err = capsys.readouterr().err
    assert "[MOCK]" in err


def test_cli_raw_json_and_validation_error(capsys):
    rc = main(
        [
            "raw",
            "--input-json",
            '{"action": "note", "note_id": "6750a1b2c3d4e5f600000101"}',
            "--mock",
            "-f",
            "json",
            "-q",
        ]
    )
    assert rc == 0
    items = json.loads(capsys.readouterr().out)
    assert len(items) == 1
    assert items[0]["record_id"] == "6750a1b2c3d4e5f600000101"

    bad_rc = main(["note", "invalid-id", "--dry-run"])
    assert bad_rc == 2
    assert "24 位十六进制" in capsys.readouterr().err
