"""Batch note-detail enrichment for backfilling full note text (`desc`) and exact metadata."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .client import XhsApifyClient
from .exporter import (
    _extract_image_urls,
    normalize_search_note,
    parse_chinese_count,
    write_notes_csv,
    write_notes_json,
)
from .schema import (
    DEFAULT_ACTOR_ID,
    ESTIMATED_COST_USD,
    HEX_24_RE,
    NOTE_NODE_TYPES,
    ValidationError,
)


@dataclass
class EnrichProgress:
    index: int
    total_targets: int
    note_id: str
    from_checkpoint: bool
    desc_length: int
    error: str | None = None
    cumulative_live_calls: int = 0
    cumulative_cost_usd: float = 0.0


@dataclass
class EnrichResult:
    input_path: str
    total_notes: int
    repaired_from_raw: int
    already_had_desc: int
    eligible_notes: int
    reused_from_checkpoint: int
    live_fetched: int
    newly_filled_desc: int
    empty_desc_after_fetch: int
    failed_count: int
    stop_reason: str
    estimated_cost_usd: float
    actual_cost_usd: float
    output_csv: str | None = None
    output_json: str | None = None
    checkpoint_dir: str | None = None
    error: str | None = None
    notes: list[dict[str, Any]] = field(default_factory=list)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "input_path": self.input_path,
            "total_notes": self.total_notes,
            "repaired_from_raw": self.repaired_from_raw,
            "already_had_desc": self.already_had_desc,
            "eligible_notes": self.eligible_notes,
            "reused_from_checkpoint": self.reused_from_checkpoint,
            "live_fetched": self.live_fetched,
            "newly_filled_desc": self.newly_filled_desc,
            "empty_desc_after_fetch": self.empty_desc_after_fetch,
            "failed_count": self.failed_count,
            "stop_reason": self.stop_reason,
            "estimated_cost_usd": round(self.estimated_cost_usd, 4),
            "actual_cost_usd": round(self.actual_cost_usd, 4),
            "output_csv": self.output_csv,
            "output_json": self.output_json,
            "checkpoint_dir": self.checkpoint_dir,
            "error": self.error,
        }


def _rehydrate_note_from_raw(note: dict[str, Any]) -> bool:
    """Backfill missing normalized fields from an attached `raw` search payload at zero cost."""
    raw = note.get("raw")
    if not isinstance(raw, dict):
        return False

    rebuilt = normalize_search_note(
        raw,
        include_raw=False,
        search_keyword=str(note.get("search_keyword") or "") or None,
    )
    changed = False

    for key in (
        "title",
        "desc",
        "author_nickname",
        "author_id",
        "note_type",
        "posted_at",
        "note_url",
        "cover_url",
        "liked_count_raw",
    ):
        if not str(note.get(key) or "").strip() and str(rebuilt.get(key) or "").strip():
            note[key] = rebuilt[key]
            changed = True

    for int_key in ("liked_count", "collected_count", "comment_count"):
        cur = parse_chinese_count(note.get(int_key))
        cand = parse_chinese_count(rebuilt.get(int_key))
        if cur == 0 and cand > 0:
            note[int_key] = cand
            changed = True

    cur_img_count = parse_chinese_count(note.get("image_count"))
    cand_img_count = parse_chinese_count(rebuilt.get("image_count"))
    if cand_img_count > cur_img_count and rebuilt.get("image_urls"):
        note["image_count"] = cand_img_count
        note["image_urls"] = rebuilt["image_urls"]
        changed = True

    return changed


def load_notes_file(input_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any] | None, int]:
    """Load exported notes from JSON or CSV and backfill any missing fields from `raw`."""
    if not input_path.exists():
        raise ValidationError(f"输入文件不存在: {input_path}")

    suffix = input_path.suffix.lower()
    metadata: dict[str, Any] | None = None
    notes: list[dict[str, Any]] = []

    if suffix == ".json":
        try:
            payload = json.loads(input_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValidationError(f"JSON 解析失败: {exc}") from exc

        if isinstance(payload, dict) and isinstance(payload.get("notes"), list):
            metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None
            raw_notes = payload["notes"]
        elif isinstance(payload, list):
            raw_notes = payload
        else:
            raise ValidationError("JSON 输入必须是包含 notes 列表的对象或笔记数组。")

        for entry in raw_notes:
            if not isinstance(entry, dict):
                continue
            if "note_id" in entry:
                notes.append(dict(entry))
            else:
                notes.append(normalize_search_note(entry, include_raw=True))
    elif suffix == ".csv":
        with input_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                item: dict[str, Any] = dict(row)
                item["liked_count"] = parse_chinese_count(item.get("liked_count"))
                item["collected_count"] = parse_chinese_count(item.get("collected_count"))
                item["comment_count"] = parse_chinese_count(item.get("comment_count"))
                item["image_count"] = parse_chinese_count(item.get("image_count"))
                if item.get("rank") not in (None, ""):
                    try:
                        item["rank"] = int(str(item["rank"]).strip())
                    except ValueError:
                        pass
                notes.append(item)
    else:
        raise ValidationError(f"不支持的输入文件后缀: {suffix}（仅支持 .json 或 .csv）")

    repaired = 0
    for idx, note in enumerate(notes, start=1):
        if _rehydrate_note_from_raw(note):
            repaired += 1
        note.setdefault("rank", idx)
        note.setdefault("desc", "")
        note.setdefault("posted_at", "")
        note["liked_count"] = parse_chinese_count(note.get("liked_count"))
        note["collected_count"] = parse_chinese_count(note.get("collected_count"))
        note["comment_count"] = parse_chinese_count(note.get("comment_count"))
        note["image_count"] = parse_chinese_count(note.get("image_count"))

    return notes, metadata, repaired


def _extract_detail_fields(detail_item: dict[str, Any]) -> dict[str, Any]:
    data = detail_item.get("data") if isinstance(detail_item.get("data"), dict) else detail_item
    if isinstance(data.get("note_card"), dict):
        data = {**data, **data["note_card"]}

    body = ""
    for key in ("text", "desc", "content", "description"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            body = val.strip()
            break

    posted_at_raw = data.get("posted_at") or data.get("publish_time") or data.get("create_time")
    posted_at = str(posted_at_raw).strip() if posted_at_raw not in (None, "") else ""

    title_raw = data.get("title") or data.get("display_title")
    title = str(title_raw).replace("\n", " ").strip() if title_raw not in (None, "") else ""

    images = _extract_image_urls(data)

    note_type = str(data.get("type") or data.get("note_type") or "").strip()
    if not note_type and isinstance(data.get("is_video"), bool):
        note_type = "video" if data["is_video"] else "normal"

    return {
        "desc": body,
        "posted_at": posted_at,
        "title": title,
        "images": images,
        "note_type": note_type,
        "liked_count": parse_chinese_count(data.get("liked_count") or data.get("like_count")),
        "collected_count": parse_chinese_count(data.get("collected_count") or data.get("collect_count")),
        "comment_count": parse_chinese_count(data.get("comments_count") or data.get("comment_count")),
    }


def _merge_detail_into_note(note: dict[str, Any], detail_item: dict[str, Any]) -> int:
    """Merge detail fields without clobbering richer metadata from search."""
    parsed = _extract_detail_fields(detail_item)

    if parsed["desc"]:
        note["desc"] = parsed["desc"]

    existing_posted = str(note.get("posted_at") or "").strip()
    cand_posted = parsed["posted_at"]
    if cand_posted and (
        not existing_posted
        or (existing_posted.endswith("T00:00:00+00:00") and not cand_posted.endswith("T00:00:00+00:00"))
    ):
        note["posted_at"] = cand_posted

    if not str(note.get("title") or "").strip() and parsed["title"]:
        note["title"] = parsed["title"]

    if not str(note.get("note_type") or "").strip() and parsed["note_type"]:
        note["note_type"] = parsed["note_type"]

    existing_img_count = parse_chinese_count(note.get("image_count"))
    if len(parsed["images"]) > existing_img_count:
        note["image_count"] = len(parsed["images"])
        note["image_urls"] = " | ".join(parsed["images"])
        if not str(note.get("cover_url") or "").strip():
            note["cover_url"] = parsed["images"][0]

    for int_key in ("liked_count", "collected_count", "comment_count"):
        if parse_chinese_count(note.get(int_key)) == 0 and parsed[int_key] > 0:
            note[int_key] = parsed[int_key]

    return len(parsed["desc"])


def _select_target_indices(
    notes: list[dict[str, Any]],
    *,
    force: bool,
    min_likes: int | None,
    limit: int | None,
) -> list[int]:
    if limit is not None and limit <= 0:
        return []
    indices: list[int] = []
    for idx, note in enumerate(notes):
        nid = str(note.get("note_id") or "").strip()
        if not HEX_24_RE.match(nid):
            continue
        if not force and str(note.get("desc") or "").strip():
            continue
        if min_likes is not None and parse_chinese_count(note.get("liked_count")) < min_likes:
            continue
        indices.append(idx)
        if limit is not None and len(indices) >= limit:
            break
    return indices


def _checkpoint_path(checkpoint_dir: Path, note_id: str) -> Path:
    return checkpoint_dir / f"{note_id}.json"


def _is_fatal_account_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in (
            "hard limit",
            "usage limit",
            "quota",
            "unauthorized",
            "user-or-token-not-found",
            "401",
            "payment required",
        )
    )


def plan_enrich_notes(
    *,
    input_path: Path,
    node_type: str = "images",
    limit: int | None = None,
    min_likes: int | None = None,
    max_budget_usd: float | None = 1.0,
    force: bool = False,
    checkpoint_dir: Path | None = None,
    output_csv: Path | None = None,
    output_json: Path | None = None,
) -> dict[str, Any]:
    if node_type not in NOTE_NODE_TYPES:
        raise ValidationError(f"node_type 无效: {node_type!r}，可选值: {', '.join(NOTE_NODE_TYPES)}")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
        raise ValidationError(f"limit 必须是 >= 0 的整数，当前值: {limit!r}")
    if max_budget_usd is not None and (isinstance(max_budget_usd, bool) or max_budget_usd < 0):
        raise ValidationError(f"max_budget_usd 必须是 >= 0 的数字，当前值: {max_budget_usd!r}")

    notes, _, repaired = load_notes_file(input_path)
    already_had = sum(1 for n in notes if str(n.get("desc") or "").strip())
    target_indices = _select_target_indices(
        notes, force=force, min_likes=min_likes, limit=limit
    )

    cached_count = 0
    if checkpoint_dir is not None and checkpoint_dir.exists():
        for idx in target_indices:
            nid = str(notes[idx].get("note_id") or "").strip()
            if _checkpoint_path(checkpoint_dir, nid).exists():
                cached_count += 1

    unit_cost = ESTIMATED_COST_USD["note"]
    planned_live = max(0, len(target_indices) - cached_count)
    if max_budget_usd is not None:
        affordable = int((max_budget_usd + 1e-9) // unit_cost)
        capped_live = min(planned_live, affordable)
    else:
        capped_live = planned_live

    return {
        "input_path": str(input_path),
        "total_notes": len(notes),
        "repaired_from_raw_locally": repaired,
        "already_had_desc": already_had,
        "selected_targets": len(target_indices),
        "cached_in_checkpoint": cached_count,
        "planned_live_calls": planned_live,
        "budget_capped_live_calls": capped_live,
        "unit_cost_usd": unit_cost,
        "estimated_cost_usd": round(capped_live * unit_cost, 4),
        "max_budget_usd": max_budget_usd,
        "node_type": node_type,
        "min_likes": min_likes,
        "limit": limit,
        "checkpoint_dir": str(checkpoint_dir) if checkpoint_dir else None,
        "output_csv": str(output_csv) if output_csv else None,
        "output_json": str(output_json) if output_json else None,
        "sample_note_ids": [str(notes[i]["note_id"]) for i in target_indices[:5]],
    }


def enrich_notes_with_details(
    *,
    input_path: Path,
    node_type: str = "images",
    limit: int | None = None,
    min_likes: int | None = None,
    max_budget_usd: float | None = 1.0,
    force: bool = False,
    checkpoint_dir: Path | None = None,
    output_csv: Path | None = None,
    output_json: Path | None = None,
    token: str | None = None,
    actor_id: str = DEFAULT_ACTOR_ID,
    mock: bool = False,
    timeout_secs: int | None = None,
    client: XhsApifyClient | None = None,
    on_progress: Callable[[EnrichProgress], None] | None = None,
) -> EnrichResult:
    if node_type not in NOTE_NODE_TYPES:
        raise ValidationError(f"node_type 无效: {node_type!r}，可选值: {', '.join(NOTE_NODE_TYPES)}")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
        raise ValidationError(f"limit 必须是 >= 0 的整数，当前值: {limit!r}")
    if max_budget_usd is not None and (isinstance(max_budget_usd, bool) or max_budget_usd < 0):
        raise ValidationError(f"max_budget_usd 必须是 >= 0 的数字，当前值: {max_budget_usd!r}")

    notes, metadata, repaired = load_notes_file(input_path)
    already_had = sum(1 for n in notes if str(n.get("desc") or "").strip())
    target_indices = _select_target_indices(
        notes, force=force, min_likes=min_likes, limit=limit
    )

    unit_cost = ESTIMATED_COST_USD["note"]
    reused = 0
    live_fetched = 0
    newly_filled = 0
    empty_after_fetch = 0
    failed = 0
    actual_cost = 0.0
    estimated_cost = 0.0
    stop_reason = "completed"
    fatal_error: str | None = None

    active_client: XhsApifyClient | None = client

    for pos, idx in enumerate(target_indices, start=1):
        note = notes[idx]
        nid = str(note.get("note_id") or "").strip()

        detail_item: dict[str, Any] | None = None
        from_ckpt = False

        if checkpoint_dir is not None:
            ckpt_file = _checkpoint_path(checkpoint_dir, nid)
            if ckpt_file.exists():
                try:
                    cached = json.loads(ckpt_file.read_text(encoding="utf-8"))
                    if isinstance(cached, dict):
                        detail_item = cached.get("item") if isinstance(cached.get("item"), dict) else cached
                        from_ckpt = True
                except (OSError, json.JSONDecodeError):
                    detail_item = None

        if detail_item is None:
            if max_budget_usd is not None and (estimated_cost + unit_cost) > (max_budget_usd + 1e-9):
                stop_reason = "budget_limit_reached"
                break

            if active_client is None:
                active_client = XhsApifyClient(token=token, actor_id=actor_id, mock=mock)

            try:
                # Apify rejects per-run max_total_charge_usd below this actor's $0.0321 floor,
                # so budget capping is enforced here in the loop rather than via max_total_charge_usd.
                res = active_client.run_once(
                    "note",
                    {"note_id": nid, "node_type": node_type},
                    timeout_secs=timeout_secs,
                )
            except Exception as exc:
                failed += 1
                if on_progress:
                    on_progress(
                        EnrichProgress(
                            index=pos,
                            total_targets=len(target_indices),
                            note_id=nid,
                            from_checkpoint=False,
                            desc_length=0,
                            error=str(exc),
                            cumulative_live_calls=live_fetched,
                            cumulative_cost_usd=actual_cost or estimated_cost,
                        )
                    )
                if _is_fatal_account_error(exc):
                    stop_reason = "fatal_api_error"
                    fatal_error = str(exc)
                    break
                continue

            live_fetched += 1
            if not mock:
                estimated_cost += unit_cost
                if res.actual_charge_usd is not None and res.actual_charge_usd > 0:
                    actual_cost += res.actual_charge_usd
                else:
                    actual_cost += unit_cost

            if res.items:
                detail_item = res.items[0]
                if checkpoint_dir is not None:
                    checkpoint_dir.mkdir(parents=True, exist_ok=True)
                    _checkpoint_path(checkpoint_dir, nid).write_text(
                        json.dumps(
                            {"note_id": nid, "run_id": res.run_id, "item": detail_item},
                            ensure_ascii=False,
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
            else:
                empty_after_fetch += 1
                if on_progress:
                    on_progress(
                        EnrichProgress(
                            index=pos,
                            total_targets=len(target_indices),
                            note_id=nid,
                            from_checkpoint=False,
                            desc_length=0,
                            cumulative_live_calls=live_fetched,
                            cumulative_cost_usd=actual_cost or estimated_cost,
                        )
                    )
                continue
        else:
            reused += 1

        desc_len = _merge_detail_into_note(note, detail_item)
        if desc_len > 0:
            newly_filled += 1
        else:
            empty_after_fetch += 1

        if on_progress:
            on_progress(
                EnrichProgress(
                    index=pos,
                    total_targets=len(target_indices),
                    note_id=nid,
                    from_checkpoint=from_ckpt,
                    desc_length=desc_len,
                    cumulative_live_calls=live_fetched,
                    cumulative_cost_usd=actual_cost or estimated_cost,
                )
            )

    result = EnrichResult(
        input_path=str(input_path),
        total_notes=len(notes),
        repaired_from_raw=repaired,
        already_had_desc=already_had,
        eligible_notes=len(target_indices),
        reused_from_checkpoint=reused,
        live_fetched=live_fetched,
        newly_filled_desc=newly_filled,
        empty_desc_after_fetch=empty_after_fetch,
        failed_count=failed,
        stop_reason=stop_reason,
        estimated_cost_usd=0.0 if mock else estimated_cost,
        actual_cost_usd=0.0 if mock else actual_cost,
        output_csv=str(output_csv) if output_csv else None,
        output_json=str(output_json) if output_json else None,
        checkpoint_dir=str(checkpoint_dir) if checkpoint_dir else None,
        error=fatal_error,
        notes=notes,
    )

    if output_csv is not None:
        write_notes_csv(notes, output_csv, utf8_bom=True)
    if output_json is not None:
        merged_meta = dict(metadata) if isinstance(metadata, dict) else {}
        merged_meta["enrichment"] = result.to_summary_dict()
        write_notes_json(notes, output_json, metadata=merged_meta)

    return result
