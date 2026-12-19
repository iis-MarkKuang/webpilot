"""Output formatters and file writers (JSON, JSONL, CSV, terminal summary)."""

from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path
from typing import Any

SUPPORTED_FORMATS = ("summary", "json", "jsonl", "csv")


def flatten_dict(
    obj: Any,
    *,
    prefix: str = "",
    sep: str = ".",
) -> dict[str, Any]:
    """Flatten nested dicts for tabular CSV export while preserving lists as compact JSON."""
    if not isinstance(obj, dict):
        return {prefix or "value": obj}

    flat: dict[str, Any] = {}
    for key, val in obj.items():
        col = f"{prefix}{sep}{key}" if prefix else str(key)
        if isinstance(val, dict):
            if not val:
                flat[col] = ""
            else:
                flat.update(flatten_dict(val, prefix=col, sep=sep))
        elif isinstance(val, list):
            flat[col] = json.dumps(val, ensure_ascii=False)
        else:
            flat[col] = val
    return flat


def infer_format(output_path: Path | None, explicit_format: str | None) -> str:
    if explicit_format:
        if explicit_format not in SUPPORTED_FORMATS:
            raise ValueError(f"不支持的输出格式: {explicit_format}")
        return explicit_format

    if output_path is not None:
        ext = output_path.suffix.lower()
        if ext == ".json":
            return "json"
        if ext in (".jsonl", ".ndjson"):
            return "jsonl"
        if ext == ".csv":
            return "csv"
        return "json"

    return "summary"


def _pick_first(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        val = data.get(key)
        if val not in (None, ""):
            return val
    return None


def _summarize_item(item: dict[str, Any], idx: int) -> str:
    data = item.get("data") if isinstance(item.get("data"), dict) else item
    record_id = item.get("record_id") or _pick_first(
        data, "id", "note_id", "user_id", "sku_id", "review_id", "comment_id"
    )
    title = _pick_first(data, "title", "display_title", "content", "nickname", "name", "desc")

    user_obj = data.get("user") or data.get("user_info")
    author = (
        _pick_first(user_obj, "nickname", "name")
        if isinstance(user_obj, dict)
        else _pick_first(data, "nickname", "shop_name")
    )

    interact = data.get("interact_info") if isinstance(data.get("interact_info"), dict) else data
    likes = _pick_first(interact, "liked_count", "like_count")
    comments = _pick_first(interact, "comment_count", "comments_count")
    collects = _pick_first(interact, "collected_count")
    fans = _pick_first(data, "fans", "fans_count")
    price = _pick_first(data, "price")
    url = _pick_first(data, "note_url", "url")

    headline = str(title).replace("\n", " ").strip() if title else "(无标题/原始结构)"
    if len(headline) > 72:
        headline = headline[:69] + "..."

    meta_parts: list[str] = []
    if record_id:
        meta_parts.append(f"id={record_id}")
    if author and author != title:
        meta_parts.append(f"作者={author}")
    if likes is not None:
        meta_parts.append(f"赞={likes}")
    if collects is not None:
        meta_parts.append(f"藏={collects}")
    if comments is not None:
        meta_parts.append(f"评={comments}")
    if fans is not None:
        meta_parts.append(f"粉丝={fans}")
    if price is not None:
        meta_parts.append(f"价格={price}")
    if url:
        meta_parts.append(str(url))

    meta = " | ".join(meta_parts)
    return f"{idx:2d}. {headline}\n    {meta}" if meta else f"{idx:2d}. {headline}"


def format_items(items: list[dict[str, Any]], fmt: str) -> str:
    if fmt == "json":
        return json.dumps(items, ensure_ascii=False, indent=2) + "\n"

    if fmt == "jsonl":
        if not items:
            return ""
        return "\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n"

    if fmt == "csv":
        if not items:
            return ""
        rows = [flatten_dict(item) for item in items]
        fieldnames: list[str] = []
        seen: set[str] = set()
        for row in rows:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "" if row.get(k) is None else row.get(k) for k in fieldnames})
        return buf.getvalue()

    if fmt == "summary":
        if not items:
            return "未返回任何数据记录。\n"
        lines = [_summarize_item(item, i) for i, item in enumerate(items, start=1)]
        return "\n".join(lines) + "\n"

    raise ValueError(f"不支持的输出格式: {fmt}")


def write_output(
    content: str,
    output_path: Path | None = None,
    *,
    utf8_bom: bool = False,
) -> None:
    if output_path is None:
        sys.stdout.write(content)
        return

    output_path.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8-sig" if utf8_bom else "utf-8"
    output_path.write_text(content, encoding=encoding)
