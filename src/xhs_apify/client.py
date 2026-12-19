"""Apify client wrapper for EveryInfra Xiaohongshu API."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from apify_client import ApifyClient
from dotenv import load_dotenv

from .mock_data import generate_mock_result
from .schema import ACTION_SPECS, DEFAULT_ACTOR_ID, ESTIMATED_COST_USD, build_run_input


class MissingTokenError(RuntimeError):
    """Raised when no valid Apify API token is available for a live run."""


@dataclass
class RunResult:
    action: str
    run_input: dict[str, Any]
    items: list[dict[str, Any]]
    run_id: str | None = None
    dataset_id: str | None = None
    dataset_url: str | None = None
    status: str = "SUCCEEDED"
    pagination: dict[str, Any] = field(default_factory=dict)
    raw_output: dict[str, Any] | None = None
    is_mock: bool = False
    estimated_cost_usd: float = 0.0
    actual_charge_usd: float | None = None


def _read_run_field(run: Any, snake_name: str, camel_name: str) -> Any:
    if isinstance(run, dict):
        if snake_name in run:
            return run[snake_name]
        return run.get(camel_name)
    return getattr(run, snake_name, None)


def _extract_item_record_id(item: dict[str, Any]) -> str | None:
    if not isinstance(item, dict):
        return None
    rid = item.get("record_id")
    if rid not in (None, ""):
        return str(rid).strip()
    data = item.get("data") if isinstance(item.get("data"), dict) else item
    for key in ("id", "note_id", "comment_id", "user_id", "userid", "sku_id", "review_id"):
        val = data.get(key)
        if val not in (None, ""):
            return str(val).strip()
    return None


def _unpack_nested_items(
    action: str,
    items: list[dict[str, Any]],
    raw_output: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Unpack request-priced single-row wrappers if an Actor returns nested lists."""
    list_keys = ("items", "notes", "comments", "users", "products", "reviews")

    def _wrap_list(nested: list[Any]) -> list[dict[str, Any]]:
        unpacked: list[dict[str, Any]] = []
        for entry in nested:
            if not isinstance(entry, dict):
                continue
            if "data" in entry and isinstance(entry["data"], dict) and "action" in entry:
                unpacked.append(entry)
            else:
                rid = _extract_item_record_id(entry)
                unpacked.append({"action": action, "record_id": rid, "data": entry})
        return unpacked

    if len(items) == 1 and isinstance(items[0], dict):
        first = items[0]
        container = first.get("data") if isinstance(first.get("data"), dict) else first
        for key in list_keys:
            nested = container.get(key)
            if isinstance(nested, list) and nested and all(isinstance(x, dict) for x in nested):
                return _wrap_list(nested)

    if not items and isinstance(raw_output, dict):
        container = raw_output.get("data")
        if isinstance(container, dict):
            for key in list_keys:
                nested = container.get(key)
                if isinstance(nested, list) and nested:
                    return _wrap_list(nested)
        elif isinstance(container, list) and container:
            return _wrap_list(container)

    return items


def _extract_pagination(
    raw_output: dict[str, Any] | None,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    pag: dict[str, Any] = {}
    if isinstance(raw_output, dict):
        if isinstance(raw_output.get("pagination"), dict):
            pag.update(raw_output["pagination"])
        for container in (raw_output, raw_output.get("data")):
            if isinstance(container, dict):
                for key in ("has_more", "search_id", "session_id", "next_cursor", "cursor"):
                    if key in container and container[key] not in (None, "") and key not in pag:
                        pag[key] = container[key]
    if len(items) == 1 and isinstance(items[0], dict):
        item_pag = items[0].get("pagination")
        if isinstance(item_pag, dict):
            for k, v in item_pag.items():
                if k not in pag:
                    pag[k] = v
    return pag


def resolve_api_token(explicit_token: str | None = None) -> str | None:
    """Resolve Apify token from explicit argument, environment, or local .env file."""
    load_dotenv(override=False)
    token = (
        explicit_token
        or os.environ.get("APIFY_API_TOKEN")
        or os.environ.get("APIFY_TOKEN")
        or ""
    ).strip()
    if not token or token == "<YOUR_API_TOKEN>":
        return None
    return token


class XhsApifyClient:
    """High-level wrapper around `blushing_parachute/everyinfra-xiaohongshu-api`."""

    def __init__(
        self,
        token: str | None = None,
        *,
        actor_id: str = DEFAULT_ACTOR_ID,
        mock: bool = False,
        apify_client: Any | None = None,
    ) -> None:
        self.actor_id = actor_id
        self.mock = mock
        self._apify_client = apify_client
        self._token = resolve_api_token(token)

        if not self.mock and self._apify_client is None and not self._token:
            raise MissingTokenError(
                "未找到 Apify API Token。请通过以下任一方式配置（不要把 Token 直接发在聊天里）：\n"
                "  1. 在 Cursor Dashboard -> Cloud Agents -> Secrets 中添加 APIFY_API_TOKEN\n"
                "  2. 本地运行时在环境变量或 .env 文件中设置 APIFY_API_TOKEN=apify_api_...\n"
                "  3. 如只想先离线测试命令与导出格式，可加 --mock 或 --dry-run 参数。"
            )

    def _get_apify_client(self) -> Any:
        if self._apify_client is None:
            self._apify_client = ApifyClient(self._token)
        return self._apify_client

    def run_once(
        self,
        action: str,
        params: dict[str, Any],
        *,
        max_total_charge_usd: float | None = None,
        timeout_secs: int | None = None,
    ) -> RunResult:
        """Validate input and execute a single Actor run (one page/request)."""
        run_input = build_run_input(action, params)
        estimated_cost = ESTIMATED_COST_USD.get(action, 0.0)

        if self.mock:
            items, pagination = generate_mock_result(run_input)
            return RunResult(
                action=action,
                run_input=run_input,
                items=items,
                run_id="mock-run-id",
                dataset_id="mock-dataset-id",
                dataset_url=None,
                status="SUCCEEDED",
                pagination=pagination,
                raw_output={"pagination": pagination, "mock": True},
                is_mock=True,
                estimated_cost_usd=estimated_cost,
                actual_charge_usd=0.0,
            )

        client = self._get_apify_client()
        call_kwargs: dict[str, Any] = {"run_input": run_input}
        if max_total_charge_usd is not None:
            call_kwargs["max_total_charge_usd"] = Decimal(str(max_total_charge_usd))
        if timeout_secs is not None:
            call_kwargs["run_timeout"] = timedelta(seconds=timeout_secs)

        run = client.actor(self.actor_id).call(**call_kwargs)
        if run is None:
            raise RuntimeError("Apify Actor 运行未返回结果对象，请检查 Token 权限或 Actor 状态。")

        run_id = _read_run_field(run, "id", "id")
        status = str(_read_run_field(run, "status", "status") or "UNKNOWN")
        dataset_id = _read_run_field(run, "default_dataset_id", "defaultDatasetId")
        kv_store_id = _read_run_field(
            run, "default_key_value_store_id", "defaultKeyValueStoreId"
        )
        charge_raw = _read_run_field(
            run, "external_charged_total_usd", "externalChargedTotalUsd"
        )
        if charge_raw is None:
            charge_raw = _read_run_field(run, "usage_total_usd", "usageTotalUsd")
        actual_charge = float(charge_raw) if charge_raw is not None else None

        items: list[dict[str, Any]] = []
        if dataset_id:
            items = list(client.dataset(dataset_id).iterate_items())

        raw_output: dict[str, Any] | None = None
        if kv_store_id:
            try:
                record = client.key_value_store(kv_store_id).get_record("OUTPUT")
                if isinstance(record, dict) and isinstance(record.get("value"), dict):
                    raw_output = record["value"]
            except Exception:
                raw_output = None

        items = _unpack_nested_items(action, items, raw_output)
        pagination = _extract_pagination(raw_output, items)
        dataset_url = (
            f"https://console.apify.com/storage/datasets/{dataset_id}"
            if dataset_id
            else None
        )

        return RunResult(
            action=action,
            run_input=run_input,
            items=items,
            run_id=run_id,
            dataset_id=dataset_id,
            dataset_url=dataset_url,
            status=status,
            pagination=pagination,
            raw_output=raw_output,
            is_mock=False,
            estimated_cost_usd=estimated_cost,
            actual_charge_usd=actual_charge,
        )

    def run_paginated(
        self,
        action: str,
        params: dict[str, Any],
        *,
        max_pages: int = 1,
        max_total_charge_usd: float | None = None,
        timeout_secs: int | None = None,
        target_unique: int | None = None,
        stop_on_no_new_ids: bool = False,
        stop_on_error: bool = False,
    ) -> list[RunResult]:
        """Run one or more pages explicitly (defaults to 1 page to avoid unexpected spend)."""
        if max_pages < 1:
            raise ValueError("max_pages 必须 >= 1")

        spec = ACTION_SPECS.get(action)
        current_params = dict(params)
        results: list[RunResult] = []
        seen_ids: set[str] = set()

        for page_idx in range(max_pages):
            try:
                result = self.run_once(
                    action,
                    current_params,
                    max_total_charge_usd=max_total_charge_usd,
                    timeout_secs=timeout_secs,
                )
            except Exception:
                if stop_on_error and results:
                    break
                raise
            results.append(result)

            new_ids = 0
            for item in result.items:
                rid = _extract_item_record_id(item)
                if rid is not None and rid not in seen_ids:
                    seen_ids.add(rid)
                    new_ids += 1

            if target_unique is not None and len(seen_ids) >= target_unique:
                break
            if page_idx + 1 >= max_pages or spec is None or spec.pagination == "none":
                break
            if not result.items:
                break
            if stop_on_no_new_ids and new_ids == 0:
                break
            if result.pagination.get("has_more") is False:
                break

            if spec.pagination == "page":
                default_start = 0 if action == "product_review" else 1
                current_page = int(current_params.get("page", default_start))
                current_params["page"] = current_page + 1
                for session_key in ("search_id", "session_id"):
                    if session_key in spec.optional:
                        val = result.pagination.get(session_key)
                        if val:
                            current_params[session_key] = str(val)
            elif spec.pagination == "cursor":
                next_cursor = result.pagination.get("next_cursor") or result.pagination.get("cursor")
                if not next_cursor or next_cursor == current_params.get("cursor"):
                    break
                current_params["cursor"] = str(next_cursor)
            elif spec.pagination == "topic":
                last_ct = result.pagination.get("last_note_ct")
                last_id = result.pagination.get("last_note_id")
                cursor_score = result.pagination.get("cursor_score")
                if not (last_ct and last_id and cursor_score):
                    break
                current_params["last_note_ct"] = str(last_ct)
                current_params["last_note_id"] = str(last_id)
                current_params["cursor_score"] = str(cursor_score)

        return results

    def search(self, keyword: str, **kwargs: Any) -> RunResult:
        return self.run_once("search", {"keyword": keyword, **kwargs})

    def note(self, note_id: str, **kwargs: Any) -> RunResult:
        return self.run_once("note", {"note_id": note_id, **kwargs})

    def comments(self, note_id: str, **kwargs: Any) -> RunResult:
        return self.run_once("comments", {"note_id": note_id, **kwargs})

    def sub_comments(self, note_id: str, comment_id: str, **kwargs: Any) -> RunResult:
        return self.run_once(
            "sub_comments",
            {"note_id": note_id, "comment_id": comment_id, **kwargs},
        )

    def user_info(self, user_id: str) -> RunResult:
        return self.run_once("user_info", {"user_id": user_id})

    def user_post(self, user_id: str, **kwargs: Any) -> RunResult:
        return self.run_once("user_post", {"user_id": user_id, **kwargs})

    def user_followers(self, user_id: str, **kwargs: Any) -> RunResult:
        return self.run_once("user_followers", {"user_id": user_id, **kwargs})

    def user_search(self, keyword: str, **kwargs: Any) -> RunResult:
        return self.run_once("user_search", {"keyword": keyword, **kwargs})

    def topic(self, topic_id: str, **kwargs: Any) -> RunResult:
        return self.run_once("topic", {"topic_id": topic_id, **kwargs})

    def product_search(self, keyword: str, **kwargs: Any) -> RunResult:
        return self.run_once("product_search", {"keyword": keyword, **kwargs})

    def product_detail(self, sku_id: str) -> RunResult:
        return self.run_once("product_detail", {"sku_id": sku_id})

    def product_review(self, new_sku_id: str, **kwargs: Any) -> RunResult:
        return self.run_once("product_review", {"new_sku_id": new_sku_id, **kwargs})
