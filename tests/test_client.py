"""Unit tests for XhsApifyClient (mock mode, fake Apify SDK, pagination, token handling)."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from xhs_apify.client import MissingTokenError, XhsApifyClient


class FakeDatasetClient:
    def __init__(self, items):
        self._items = items

    def iterate_items(self):
        return iter(self._items)


class FakeKVClient:
    def __init__(self, value):
        self._value = value

    def get_record(self, key):
        assert key == "OUTPUT"
        return {"key": key, "value": self._value}


class FakeActorClient:
    def __init__(self, calls, runs_by_call):
        self._calls = calls
        self._runs_by_call = runs_by_call

    def call(self, **kwargs):
        idx = len(self._calls)
        self._calls.append(kwargs)
        return self._runs_by_call[idx]


class FakeApifyClient:
    def __init__(self, runs_by_call, datasets, kv_stores):
        self.calls = []
        self._runs_by_call = runs_by_call
        self._datasets = datasets
        self._kv_stores = kv_stores

    def actor(self, actor_id):
        self.last_actor_id = actor_id
        return FakeActorClient(self.calls, self._runs_by_call)

    def dataset(self, dataset_id):
        return FakeDatasetClient(self._datasets[dataset_id])

    def key_value_store(self, kv_id):
        return FakeKVClient(self._kv_stores[kv_id])


def test_missing_token_raises(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APIFY_API_TOKEN", raising=False)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with pytest.raises(MissingTokenError):
        XhsApifyClient()


def test_placeholder_token_rejected(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APIFY_API_TOKEN", "<YOUR_API_TOKEN>")
    with pytest.raises(MissingTokenError):
        XhsApifyClient()


def test_mock_paginated_search_and_cursor_comments():
    client = XhsApifyClient(mock=True)

    search_pages = client.run_paginated("search", {"keyword": "coffee"}, max_pages=2)
    assert len(search_pages) == 2
    assert search_pages[0].run_input.get("page", 1) == 1
    assert search_pages[1].run_input["page"] == 2
    assert all(p.is_mock for p in search_pages)

    note_id = "6750a1b2c3d4e5f600000101"
    comment_pages = client.run_paginated("comments", {"note_id": note_id}, max_pages=2)
    assert len(comment_pages) == 2
    assert comment_pages[0].pagination["next_cursor"] == "mock_cursor_2"
    assert comment_pages[1].run_input["cursor"] == "mock_cursor_2"


def test_apify_v3_run_model_and_cursor_pagination():
    note_id = "6750a1b2c3d4e5f600000101"
    run1 = SimpleNamespace(
        id="run_1",
        status="SUCCEEDED",
        default_dataset_id="ds_1",
        default_key_value_store_id="kv_1",
        external_charged_total_usd=Decimal("0.0121"),
    )
    run2 = SimpleNamespace(
        id="run_2",
        status="SUCCEEDED",
        default_dataset_id="ds_2",
        default_key_value_store_id="kv_2",
        external_charged_total_usd=Decimal("0.0121"),
    )
    fake = FakeApifyClient(
        runs_by_call=[run1, run2],
        datasets={
            "ds_1": [{"record_id": "c1", "data": {"content": "hello"}}],
            "ds_2": [{"record_id": "c2", "data": {"content": "world"}}],
        },
        kv_stores={
            "kv_1": {"pagination": {"next_cursor": "cur_page_2"}},
            "kv_2": {"pagination": {"next_cursor": ""}},
        },
    )

    client = XhsApifyClient(apify_client=fake)
    pages = client.run_paginated(
        "comments",
        {"note_id": note_id},
        max_pages=3,
        max_total_charge_usd=0.05,
    )

    assert len(pages) == 2
    assert fake.calls[0]["max_total_charge_usd"] == Decimal("0.05")
    assert fake.calls[1]["run_input"]["cursor"] == "cur_page_2"
    assert pages[0].dataset_url == "https://console.apify.com/storage/datasets/ds_1"
    assert pages[0].actual_charge_usd == pytest.approx(0.0121)


def test_search_propagates_session_tokens_and_unpacks_nested_items():
    run1 = SimpleNamespace(
        id="run_s1",
        status="SUCCEEDED",
        default_dataset_id="ds_s1",
        default_key_value_store_id="kv_s1",
        usage_total_usd=Decimal("0.0321"),
    )
    run2 = SimpleNamespace(
        id="run_s2",
        status="SUCCEEDED",
        default_dataset_id="ds_s2",
        default_key_value_store_id="kv_s2",
        usage_total_usd=Decimal("0.0321"),
    )
    fake = FakeApifyClient(
        runs_by_call=[run1, run2],
        datasets={
            "ds_s1": [
                {
                    "action": "search",
                    "data": {
                        "items": [
                            {"id": "n1", "title": "胡同1", "liked_count": 100},
                            {"id": "n2", "title": "胡同2", "liked_count": 90},
                        ]
                    },
                }
            ],
            "ds_s2": [
                {"action": "search", "record_id": "n3", "data": {"id": "n3", "liked_count": 80}},
            ],
        },
        kv_stores={
            "kv_s1": {"pagination": {"search_id": "sid_abc", "session_id": "sess_xyz", "has_more": True}},
            "kv_s2": {"pagination": {"has_more": False}},
        },
    )

    client = XhsApifyClient(apify_client=fake)
    pages = client.run_paginated("search", {"keyword": "北京胡同"}, max_pages=5)

    assert len(pages) == 2
    assert len(pages[0].items) == 2
    assert pages[0].items[0]["record_id"] == "n1"
    assert fake.calls[1]["run_input"]["page"] == 2
    assert fake.calls[1]["run_input"]["search_id"] == "sid_abc"
    assert fake.calls[1]["run_input"]["session_id"] == "sess_xyz"


def test_run_paginated_stops_on_target_unique_and_partial_error():
    run1 = SimpleNamespace(
        id="run_e1",
        status="SUCCEEDED",
        default_dataset_id="ds_e1",
        default_key_value_store_id="kv_e1",
        usage_total_usd=Decimal("0.0321"),
    )

    class ErrorOnSecondCallActor(FakeActorClient):
        def call(self, **kwargs):
            idx = len(self._calls)
            self._calls.append(kwargs)
            if idx == 0:
                return run1
            raise RuntimeError("Trial limit exceeded")

    class PartialErrorApifyClient(FakeApifyClient):
        def actor(self, actor_id):
            self.last_actor_id = actor_id
            return ErrorOnSecondCallActor(self.calls, self._runs_by_call)

    fake = PartialErrorApifyClient(
        runs_by_call=[run1],
        datasets={
            "ds_e1": [
                {"action": "search", "record_id": "a1", "data": {"id": "a1"}},
                {"action": "search", "record_id": "a2", "data": {"id": "a2"}},
            ]
        },
        kv_stores={"kv_e1": {"pagination": {}}},
    )

    client = XhsApifyClient(apify_client=fake)
    pages = client.run_paginated(
        "search",
        {"keyword": "北京胡同"},
        max_pages=3,
        stop_on_error=True,
    )
    assert len(pages) == 1
    assert len(pages[0].items) == 2
