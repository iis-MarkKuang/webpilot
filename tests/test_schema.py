"""Unit tests for schema validation and payload building."""

import pytest

from xhs_apify.schema import ValidationError, build_run_input


def test_build_search_minimal_and_options():
    payload = build_run_input(
        "search",
        {
            "keyword": " coffee ",
            "page": 2,
            "page_size": 20,
            "sort": "最多点赞",
            "search_id": "",
        },
    )
    assert payload == {
        "action": "search",
        "keyword": "coffee",
        "page": 2,
        "page_size": 20,
        "sort": "最多点赞",
    }


def test_search_num_alias_canonicalized():
    payload = build_run_input("search", {"keyword": "coffee", "num": 15})
    assert payload == {"action": "search", "keyword": "coffee", "page_size": 15}


def test_search_conflicting_num_and_page_size_rejected():
    with pytest.raises(ValidationError):
        build_run_input("search", {"keyword": "coffee", "num": 10, "page_size": 20})


def test_unknown_field_rejected():
    with pytest.raises(ValidationError):
        build_run_input("search", {"keyword": "coffee", "bogus": 1})


def test_hex24_validation():
    valid_id = "6750a1b2c3d4e5f600000101"
    payload = build_run_input("note", {"note_id": valid_id, "node_type": "images"})
    assert payload == {"action": "note", "note_id": valid_id, "node_type": "images"}

    with pytest.raises(ValidationError):
        build_run_input("note", {"note_id": "not-a-24-char-hex"})


def test_enum_and_range_validation():
    with pytest.raises(ValidationError):
        build_run_input("search", {"keyword": "coffee", "sort": "不存在的排序"})

    with pytest.raises(ValidationError):
        build_run_input("search", {"keyword": "coffee", "page": 0})

    # product_review starts at page=0
    payload = build_run_input("product_review", {"new_sku_id": "sku123", "page": 0})
    assert payload["page"] == 0
