"""Schema definitions, validation, and payload construction for EveryInfra Xiaohongshu API."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

DEFAULT_ACTOR_ID = "blushing_parachute/everyinfra-xiaohongshu-api"

HEX_24_RE = re.compile(r"^[0-9a-fA-F]{24}$")

SEARCH_SORTS = ("综合", "最新", "最多点赞", "最多评论", "最多收藏", "英文优先")
SEARCH_NOTE_TYPES = ("不限", "视频笔记", "普通笔记", "直播笔记")
SEARCH_NOTE_RANGES = ("不限", "已看过", "未看过", "已关注")
SEARCH_NOTE_TIMES = ("不限", "一天内", "一周内", "一个月内", "一年内")
NOTE_NODE_TYPES = ("images", "video")
COMMENTS_SORTS = ("默认", "最新", "最多点赞")
USER_SEARCH_TYPES = (
    "all",
    "regular_user",
    "personal_verification",
    "business_verification",
)
TOPIC_SORTS = ("最新", "最热")
PRODUCT_SEARCH_SORTS = ("综合", "销量", "价格升序", "价格降序")
PRODUCT_REVIEW_SORTS = ("综合", "最新")

ESTIMATED_COST_USD: dict[str, float] = {
    "search": 0.0321,
    "note": 0.0073,
    "comments": 0.0121,
    "sub_comments": 0.0073,
    "user_post": 0.0321,
    "user_info": 0.0073,
    "user_followers": 0.0074,
    "user_search": 0.0074,
    "topic": 0.0472,
    "product_search": 0.0520,
    "product_detail": 0.0073,
    "product_review": 0.0520,
}


class ValidationError(ValueError):
    """Raised when action inputs fail local schema validation."""


@dataclass(frozen=True)
class ActionSpec:
    name: str
    description: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    hex24_fields: tuple[str, ...] = ()
    enums: dict[str, tuple[str, ...]] = field(default_factory=dict)
    int_ranges: dict[str, tuple[int, int | None]] = field(default_factory=dict)
    list_fields: tuple[str, ...] = ()
    pagination: str = "none"  # "none" | "page" | "cursor" | "topic"


ACTION_SPECS: dict[str, ActionSpec] = {
    "search": ActionSpec(
        name="search",
        description="按关键词搜索小红书笔记",
        required=("keyword",),
        optional=(
            "page",
            "page_size",
            "num",
            "sort",
            "note_type",
            "note_range",
            "note_time",
            "search_id",
            "session_id",
        ),
        enums={
            "sort": SEARCH_SORTS,
            "note_type": SEARCH_NOTE_TYPES,
            "note_range": SEARCH_NOTE_RANGES,
            "note_time": SEARCH_NOTE_TIMES,
        },
        int_ranges={"page": (1, None), "page_size": (1, 100), "num": (1, 100)},
        pagination="page",
    ),
    "note": ActionSpec(
        name="note",
        description="按 note_id 获取单条笔记详情",
        required=("note_id",),
        optional=("node_type",),
        hex24_fields=("note_id",),
        enums={"node_type": NOTE_NODE_TYPES},
    ),
    "comments": ActionSpec(
        name="comments",
        description="获取笔记一级评论",
        required=("note_id",),
        optional=("num", "sort", "cursor"),
        hex24_fields=("note_id",),
        enums={"sort": COMMENTS_SORTS},
        int_ranges={"num": (1, 100)},
        pagination="cursor",
    ),
    "sub_comments": ActionSpec(
        name="sub_comments",
        description="获取某条评论下的二级回复",
        required=("note_id", "comment_id"),
        optional=("num", "cursor"),
        hex24_fields=("note_id", "comment_id"),
        int_ranges={"num": (1, 100)},
        pagination="cursor",
    ),
    "user_post": ActionSpec(
        name="user_post",
        description="获取博主发布的笔记列表",
        required=("user_id",),
        optional=("cursor",),
        hex24_fields=("user_id",),
        pagination="cursor",
    ),
    "user_info": ActionSpec(
        name="user_info",
        description="获取博主主页资料",
        required=("user_id",),
        hex24_fields=("user_id",),
    ),
    "user_followers": ActionSpec(
        name="user_followers",
        description="获取博主粉丝列表",
        required=("user_id",),
        optional=("cursor",),
        hex24_fields=("user_id",),
        pagination="cursor",
    ),
    "user_search": ActionSpec(
        name="user_search",
        description="按关键词搜索博主",
        required=("keyword",),
        optional=("page", "fans_count", "user_type"),
        enums={"user_type": USER_SEARCH_TYPES},
        int_ranges={"page": (1, None)},
        pagination="page",
    ),
    "topic": ActionSpec(
        name="topic",
        description="按话题 topic_id 获取笔记",
        required=("topic_id",),
        optional=("sort", "last_note_ct", "last_note_id", "cursor_score"),
        hex24_fields=("last_note_id",),
        enums={"sort": TOPIC_SORTS},
        pagination="topic",
    ),
    "product_search": ActionSpec(
        name="product_search",
        description="按关键词搜索小红书商品",
        required=("keyword",),
        optional=("page", "sort", "filters_tags"),
        enums={"sort": PRODUCT_SEARCH_SORTS},
        int_ranges={"page": (1, None)},
        list_fields=("filters_tags",),
        pagination="page",
    ),
    "product_detail": ActionSpec(
        name="product_detail",
        description="按 sku_id 获取商品详情",
        required=("sku_id",),
    ),
    "product_review": ActionSpec(
        name="product_review",
        description="按 new_sku_id 获取商品评价",
        required=("new_sku_id",),
        optional=("sort_strategy_type", "page"),
        enums={"sort_strategy_type": PRODUCT_REVIEW_SORTS},
        int_ranges={"page": (0, None)},
        pagination="page",
    ),
}


def validate_hex24(field_name: str, value: str) -> str:
    cleaned = value.strip()
    if not HEX_24_RE.match(cleaned):
        raise ValidationError(
            f"字段 '{field_name}' 必须是 24 位十六进制字符串，当前值: {value!r}"
        )
    return cleaned


def build_run_input(action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Validate parameters and construct the clean flat run_input for the Actor."""
    if action not in ACTION_SPECS:
        supported = ", ".join(ACTION_SPECS.keys())
        raise ValidationError(f"不支持的 action: {action!r}。可选值: {supported}")

    spec = ACTION_SPECS[action]
    allowed_keys = set(spec.required) | set(spec.optional)

    unknown_keys = sorted(k for k in params if k not in allowed_keys)
    if unknown_keys:
        raise ValidationError(
            f"action '{action}' 不支持以下参数: {', '.join(unknown_keys)}"
        )

    # Actor rejects conflicting page_size vs num on search
    if action == "search" and params.get("page_size") is not None and params.get("num") is not None:
        if params["page_size"] != params["num"]:
            raise ValidationError("search 中同时传入了不同的 page_size 和 num，请只保留一个。")

    payload: dict[str, Any] = {"action": action}

    for key in spec.required:
        val = params.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            raise ValidationError(f"action '{action}' 缺少必填参数: '{key}'")

    for key in (*spec.required, *spec.optional):
        if key not in params or params[key] is None:
            continue
        val = params[key]

        if isinstance(val, str):
            val = val.strip()
            if not val and key not in spec.required:
                continue

        if key in spec.list_fields:
            if not isinstance(val, list):
                raise ValidationError(f"字段 '{key}' 必须是字符串列表。")
            cleaned_list = [str(item).strip() for item in val if str(item).strip()]
            if not cleaned_list and key not in spec.required:
                continue
            val = cleaned_list

        if key in spec.int_ranges:
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValidationError(f"字段 '{key}' 必须是整数，当前值: {val!r}")
            min_v, max_v = spec.int_ranges[key]
            if val < min_v or (max_v is not None and val > max_v):
                bound = f"{min_v}..{max_v}" if max_v is not None else f">= {min_v}"
                raise ValidationError(f"字段 '{key}' 超出有效范围 ({bound})，当前值: {val}")

        if key in spec.hex24_fields:
            if not isinstance(val, str):
                raise ValidationError(f"字段 '{key}' 必须是字符串。")
            val = validate_hex24(key, val)

        if key in spec.enums:
            allowed_vals = spec.enums[key]
            if val not in allowed_vals:
                raise ValidationError(
                    f"字段 '{key}' 的值无效: {val!r}。可选值: {', '.join(allowed_vals)}"
                )

        # Canonicalize search alias num -> page_size
        target_key = "page_size" if (action == "search" and key == "num") else key
        payload[target_key] = val

    return payload
