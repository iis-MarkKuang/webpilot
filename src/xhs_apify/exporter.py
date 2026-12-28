"""Output formatters and file writers (JSON, JSONL, CSV, terminal summary)."""

from __future__ import annotations

import csv
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

SUPPORTED_FORMATS = ("summary", "json", "jsonl", "csv")

NOTE_CSV_COLUMNS = (
    "rank",
    "search_keyword",
    "note_id",
    "title",
    "desc",
    "author_nickname",
    "author_id",
    "liked_count_raw",
    "liked_count",
    "collected_count",
    "comment_count",
    "note_type",
    "posted_at",
    "note_url",
    "cover_url",
    "image_count",
    "image_urls",
)

_COUNT_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*([亿万千wWkK])?")
_HEX_24_RE = re.compile(r"^[0-9a-fA-F]{24}$")
# EveryInfra's secondary upstream source maps canonical 24-hex note IDs
# (`...00000000...`) to secondary IDs (`...00000002...`) via a fixed XOR mask.
_SECONDARY_SOURCE_XOR_MASK = 0x00000000000000020000853A
_UNIT_MULTIPLIERS = {
    "亿": 100_000_000,
    "万": 10_000,
    "w": 10_000,
    "W": 10_000,
    "千": 1_000,
    "k": 1_000,
    "K": 1_000,
}


def parse_chinese_count(value: Any) -> int:
    """Parse Xiaohongshu engagement counts (ints, commas, '100+', '1.2万', '3千', etc.)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))

    text = str(value).strip().replace(",", "").replace("，", "").replace("+", "")
    if not text:
        return 0
    match = _COUNT_RE.search(text)
    if not match:
        return 0
    num = float(match.group(1))
    unit = match.group(2)
    mult = _UNIT_MULTIPLIERS.get(unit, 1) if unit else 1
    return int(round(num * mult))


def _first_desc_line(desc: Any, max_len: int = 80) -> str:
    if not isinstance(desc, str):
        return ""
    for line in desc.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned if len(cleaned) <= max_len else cleaned[: max_len - 1] + "…"
    return ""


def _extract_cover_url(data: dict[str, Any]) -> str:
    images_list = data.get("images_list")
    if isinstance(images_list, list) and images_list:
        idx_raw = data.get("cover_image_index", 0)
        idx = idx_raw if isinstance(idx_raw, int) and 0 <= idx_raw < len(images_list) else 0
        img = images_list[idx]
        if isinstance(img, dict):
            for key in ("url_size_large", "url", "url_default", "original"):
                val = img.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()

    cover = data.get("cover")
    if isinstance(cover, dict):
        for key in ("url_default", "url_pre", "url", "url_size_large"):
            val = cover.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    for key in ("cover_url", "image_url"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()

    return ""


def _extract_image_urls(data: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()

    for list_key in ("images_list", "images"):
        images_list = data.get(list_key)
        if not isinstance(images_list, list):
            continue
        for img in images_list:
            url = ""
            if isinstance(img, dict):
                for key in ("url_size_large", "url", "url_default", "original"):
                    val = img.get(key)
                    if isinstance(val, str) and val.strip():
                        url = val.strip()
                        break
            elif isinstance(img, str) and img.strip():
                url = img.strip()
            if url and url not in seen:
                seen.add(url)
                urls.append(url)
        if urls:
            break

    if not urls:
        existing_urls = data.get("image_urls")
        if isinstance(existing_urls, str) and existing_urls.strip():
            for part in existing_urls.split("|"):
                cleaned = part.strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    urls.append(cleaned)
        elif isinstance(existing_urls, list):
            for part in existing_urls:
                cleaned = str(part).strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    urls.append(cleaned)

    if not urls:
        cover_url = _extract_cover_url(data)
        if cover_url:
            urls.append(cover_url)

    return urls


def normalize_search_note(
    item: dict[str, Any],
    *,
    include_raw: bool = False,
    search_keyword: str | None = None,
) -> dict[str, Any]:
    """Normalize a live EveryInfra Xiaohongshu search item into a flat structured record."""
    data = item.get("data") if isinstance(item.get("data"), dict) else item
    if isinstance(data.get("note_card"), dict):
        note_card = data["note_card"]
        merged = {**data, **note_card}
    else:
        merged = data

    note_id_raw = _pick_first(merged, "id", "note_id") or item.get("record_id") or ""
    note_id = str(note_id_raw).strip()

    desc_raw = _pick_first(merged, "desc", "text", "content")
    desc = str(desc_raw).strip() if desc_raw is not None else ""

    title_raw = _pick_first(merged, "title", "display_title")
    title = str(title_raw).replace("\n", " ").strip() if title_raw is not None else ""
    if not title:
        title = _first_desc_line(desc)

    user_obj = merged.get("user") or merged.get("user_info")
    if isinstance(user_obj, dict):
        author_nickname = str(_pick_first(user_obj, "nickname", "nick_name", "name") or "").strip()
        author_id = str(_pick_first(user_obj, "userid", "user_id", "id") or "").strip()
    else:
        author_nickname = str(
            _pick_first(merged, "author_nickname", "author_name", "nickname") or ""
        ).strip()
        author_id = str(_pick_first(merged, "author_id", "userid", "user_id") or "").strip()

    interact = merged.get("interact_info") if isinstance(merged.get("interact_info"), dict) else merged
    liked_raw = _pick_first(interact, "liked_count", "like_count")
    if liked_raw is None:
        liked_raw = _pick_first(merged, "liked_count", "like_count")
    collected_raw = _pick_first(interact, "collected_count", "collect_count")
    if collected_raw is None:
        collected_raw = _pick_first(merged, "collected_count", "collect_count")
    comment_raw = _pick_first(interact, "comments_count", "comment_count")
    if comment_raw is None:
        comment_raw = _pick_first(merged, "comments_count", "comment_count")

    note_type = str(_pick_first(merged, "type", "note_type") or "").strip()
    if not note_type and isinstance(merged.get("is_video"), bool):
        note_type = "video" if merged["is_video"] else "normal"

    posted_at_raw = _pick_first(merged, "posted_at", "publish_time", "create_time")
    posted_at = str(posted_at_raw).strip() if posted_at_raw is not None else ""

    note_url = str(_pick_first(merged, "note_url", "url") or "").strip()
    if not note_url and note_id:
        note_url = f"https://www.xiaohongshu.com/explore/{note_id}"

    resolved_keyword = (
        search_keyword.strip()
        if isinstance(search_keyword, str) and search_keyword.strip()
        else str(item.get("search_keyword") or merged.get("search_keyword") or "").strip()
    )

    image_urls = _extract_image_urls(merged)
    cover_url = _extract_cover_url(merged) or (image_urls[0] if image_urls else "")

    record: dict[str, Any] = {
        "search_keyword": resolved_keyword,
        "note_id": note_id,
        "title": title,
        "desc": desc,
        "author_nickname": author_nickname,
        "author_id": author_id,
        "liked_count_raw": "" if liked_raw is None else str(liked_raw),
        "liked_count": parse_chinese_count(liked_raw),
        "collected_count": parse_chinese_count(collected_raw),
        "comment_count": parse_chinese_count(comment_raw),
        "note_type": note_type,
        "posted_at": posted_at,
        "note_url": note_url,
        "cover_url": cover_url,
        "image_count": len(image_urls),
        "image_urls": " | ".join(image_urls),
    }
    if include_raw:
        record["raw"] = item
    return record


def is_secondary_source_note_id(note_id: str) -> bool:
    """Return True if a 24-hex note_id carries EveryInfra's secondary-source segment."""
    cleaned = note_id.strip().lower()
    return bool(_HEX_24_RE.match(cleaned)) and cleaned[8:16] == "00000002"


def canonicalize_note_id(note_id: str) -> str:
    """Map secondary-source (`00000002`) note IDs to their canonical `00000000` dedupe key."""
    cleaned = note_id.strip()
    if is_secondary_source_note_id(cleaned):
        return f"{int(cleaned, 16) ^ _SECONDARY_SOURCE_XOR_MASK:024x}"
    return cleaned


def _prefer_note(candidate: dict[str, Any], existing: dict[str, Any]) -> bool:
    """Choose primary-source note IDs over secondary-source ones, then higher engagement."""
    cand_primary = not is_secondary_source_note_id(str(candidate.get("note_id") or ""))
    exist_primary = not is_secondary_source_note_id(str(existing.get("note_id") or ""))
    if cand_primary != exist_primary:
        return cand_primary
    cand_score = (
        int(candidate.get("liked_count", 0)),
        int(candidate.get("collected_count", 0)),
        int(candidate.get("comment_count", 0)),
        int(candidate.get("image_count", 0)),
    )
    exist_score = (
        int(existing.get("liked_count", 0)),
        int(existing.get("collected_count", 0)),
        int(existing.get("comment_count", 0)),
        int(existing.get("image_count", 0)),
    )
    return cand_score > exist_score


def dedupe_and_sort_notes(
    items: list[dict[str, Any]],
    *,
    limit: int | None = None,
    include_raw: bool = False,
    dedupe_multisource: bool = True,
    dedupe_same_author_content: bool = False,
) -> list[dict[str, Any]]:
    """Deduplicate notes by (canonical) note_id and optionally by same-author identical text."""
    by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        norm = normalize_search_note(item, include_raw=include_raw)
        nid = norm["note_id"]
        if not nid:
            continue
        key = canonicalize_note_id(nid) if dedupe_multisource else nid
        existing = by_id.get(key)
        if existing is None or _prefer_note(norm, existing):
            by_id[key] = norm

    sorted_notes = sorted(
        by_id.values(),
        key=lambda n: (n["liked_count"], n["collected_count"], n["comment_count"]),
        reverse=True,
    )

    if dedupe_same_author_content:
        seen_content: set[tuple[str, str, str]] = set()
        filtered: list[dict[str, Any]] = []
        for note in sorted_notes:
            author_id = str(note.get("author_id") or "").strip()
            title_norm = str(note.get("title") or "").strip()
            desc_norm = str(note.get("desc") or "").strip()
            if author_id and (title_norm or desc_norm):
                content_key = (author_id, title_norm, desc_norm)
                if content_key in seen_content:
                    continue
                seen_content.add(content_key)
            filtered.append(note)
        sorted_notes = filtered

    if limit is not None:
        sorted_notes = sorted_notes[:limit]

    ranked: list[dict[str, Any]] = []
    for idx, note in enumerate(sorted_notes, start=1):
        ranked.append({"rank": idx, **note})
    return ranked


def write_notes_csv(
    notes: list[dict[str, Any]],
    output_path: Path,
    *,
    utf8_bom: bool = True,
) -> None:
    """Write normalized ranked notes to CSV with clean fixed columns."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(NOTE_CSV_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    for note in notes:
        row: dict[str, Any] = {}
        for k in NOTE_CSV_COLUMNS:
            val = note.get(k)
            if val is None:
                row[k] = ""
            elif isinstance(val, list):
                row[k] = " | ".join(str(x) for x in val if x is not None and str(x).strip())
            else:
                row[k] = val
        writer.writerow(row)
    write_output(buf.getvalue(), output_path, utf8_bom=utf8_bom)


def write_notes_json(
    notes: list[dict[str, Any]],
    output_path: Path,
    *,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Write normalized ranked notes (with optional metadata) to pretty UTF-8 JSON."""
    payload: Any = {"metadata": metadata, "notes": notes} if metadata is not None else notes
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    write_output(content, output_path, utf8_bom=False)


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
        else _pick_first(data, "author_name", "nickname", "shop_name")
    )

    interact = data.get("interact_info") if isinstance(data.get("interact_info"), dict) else data
    likes = _pick_first(interact, "liked_count", "like_count")
    comments = _pick_first(interact, "comment_count", "comments_count")
    collects = _pick_first(interact, "collected_count")
    fans = _pick_first(data, "fans", "fans_count")
    price = _pick_first(data, "price")
    url = _pick_first(data, "note_url", "url")
    if not url and item.get("action") == "search" and record_id:
        url = f"https://www.xiaohongshu.com/explore/{record_id}"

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
