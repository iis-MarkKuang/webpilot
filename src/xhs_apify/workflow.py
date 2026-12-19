"""Single-keyword Xiaohongshu search workflow and LLM tool-call wrapper."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .client import RunResult, XhsApifyClient
from .exporter import (
    normalize_search_note,
    write_notes_csv,
    write_notes_json,
)
from .schema import (
    DEFAULT_ACTOR_ID,
    ESTIMATED_COST_USD,
    SEARCH_NOTE_RANGES,
    SEARCH_NOTE_TIMES,
    SEARCH_NOTE_TYPES,
    SEARCH_SORTS,
    ValidationError,
    build_run_input,
)

SEARCH_NOTES_TOOL_NAME = "xhs_search_notes_workflow"

# Upstream Xiaohongshu search returns at most 20 notes per page even if page_size > 20.
UPSTREAM_EFFECTIVE_PAGE_SIZE = 20

SEARCH_NOTES_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": SEARCH_NOTES_TOOL_NAME,
        "description": (
            "按单个标签/关键词分页采集小红书搜索笔记，支持排序方式、目标总数上限与每页条数；"
            "自动按 note_id 去重，并在遇到空页、无新增去重笔记、has_more=false、达到 total_count 上限"
            "或触发预算上限时立即停止并返回已采集结果。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tag": {
                    "type": "string",
                    "description": "搜索标签或关键词，例如 '北京胡同'。",
                },
                "sort": {
                    "type": "string",
                    "enum": list(SEARCH_SORTS),
                    "default": "最多点赞",
                    "description": "排序方式。",
                },
                "total_count": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 10000,
                    "description": (
                        "期望采集的去重笔记数量上限（默认 10000）。实际返回数为 "
                        "min(接口可返回的去重笔记总数, total_count)。"
                    ),
                },
                "page_size": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 20,
                    "description": "每页请求条数（默认 20；注意小红书上游单页实际最多返回 20 条）。",
                },
                "note_type": {
                    "type": "string",
                    "enum": list(SEARCH_NOTE_TYPES),
                    "default": "不限",
                    "description": "可选：笔记类型过滤（普通笔记/视频笔记/直播笔记/不限）。",
                },
                "note_time": {
                    "type": "string",
                    "enum": list(SEARCH_NOTE_TIMES),
                    "default": "不限",
                    "description": "可选：发布时间过滤。",
                },
                "note_range": {
                    "type": "string",
                    "enum": list(SEARCH_NOTE_RANGES),
                    "default": "不限",
                    "description": "可选：笔记范围过滤。",
                },
                "max_pages": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "可选：硬性最大翻页上限；不传时根据 total_count 与 page_size 自动推算。",
                },
                "max_budget_usd": {
                    "type": "number",
                    "minimum": 0,
                    "description": "可选：本次工作流的最高费用预算（USD），达到后提前停止并返回已采结果。",
                },
                "max_consecutive_duplicate_pages": {
                    "type": "integer",
                    "minimum": 1,
                    "default": 1,
                    "description": "可选：连续多少页新增去重笔记为 0 时触发早停（默认 1）。",
                },
                "strict_match": {
                    "type": "boolean",
                    "default": False,
                    "description": "可选：是否只保留标题或正文严格包含完整 tag 字符串的笔记（默认 false，保留小红书原生语义/近义词召回）。",
                },
                "checkpoint_dir": {
                    "type": "string",
                    "description": "可选：每页落盘目录，支持中断后断点续传（已保存页不重复扣费）。",
                },
                "output_json": {
                    "type": "string",
                    "description": "可选：导出结果 JSON 文件路径。",
                },
                "output_csv": {
                    "type": "string",
                    "description": "可选：导出结果 CSV 文件路径（UTF-8 BOM）。",
                },
                "dry_run": {
                    "type": "boolean",
                    "default": False,
                    "description": "若为 true，仅返回分页与费用预估计划，不发起真实请求。",
                },
            },
            "required": ["tag", "sort"],
            "additionalProperties": False,
        },
    },
}


@dataclass
class PageProgress:
    page: int
    returned_count: int
    new_unique_count: int
    cumulative_unique: int
    run_id: str | None = None
    from_checkpoint: bool = False
    charge_usd: float | None = None
    has_more: bool | None = None


@dataclass
class SearchWorkflowResult:
    tag: str
    sort: str
    total_count: int
    page_size: int
    note_type: str
    note_time: str
    note_range: str
    max_pages: int
    pages_fetched: int
    pages_from_checkpoint: int
    stopped_at_page: int
    stop_reason: str
    raw_records_returned: int
    unique_notes_count: int
    returned_notes_count: int
    estimated_cost_usd: float
    actual_cost_usd: float
    notes: list[dict[str, Any]] = field(default_factory=list)
    page_logs: list[PageProgress] = field(default_factory=list)
    run_ids: list[str] = field(default_factory=list)
    error: str | None = None
    output_json: str | None = None
    output_csv: str | None = None
    is_mock: bool = False

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "tag": self.tag,
            "sort": self.sort,
            "total_count": self.total_count,
            "page_size": self.page_size,
            "note_type": self.note_type,
            "note_time": self.note_time,
            "note_range": self.note_range,
            "max_pages": self.max_pages,
            "pages_fetched": self.pages_fetched,
            "pages_from_checkpoint": self.pages_from_checkpoint,
            "stopped_at_page": self.stopped_at_page,
            "stop_reason": self.stop_reason,
            "raw_records_returned": self.raw_records_returned,
            "unique_notes_count": self.unique_notes_count,
            "returned_notes_count": self.returned_notes_count,
            "estimated_cost_usd": round(self.estimated_cost_usd, 4),
            "actual_cost_usd": round(self.actual_cost_usd, 4),
            "run_ids": self.run_ids,
            "error": self.error,
            "output_json": self.output_json,
            "output_csv": self.output_csv,
            "is_mock": self.is_mock,
        }

    def to_dict(self, *, max_inline_notes: int | None = None) -> dict[str, Any]:
        data = self.to_summary_dict()
        data["page_logs"] = [asdict(p) for p in self.page_logs]
        if max_inline_notes is not None and len(self.notes) > max_inline_notes:
            data["notes_preview"] = self.notes[:max_inline_notes]
            data["notes_truncated"] = True
        else:
            data["notes"] = self.notes
            data["notes_truncated"] = False
        return data


def _validate_workflow_inputs(
    *,
    tag: str,
    sort: str,
    total_count: int,
    page_size: int,
    note_type: str,
    note_range: str,
    note_time: str,
    max_pages: int | None,
    max_budget_usd: float | None,
    max_consecutive_duplicate_pages: int,
) -> tuple[dict[str, Any], int]:
    if isinstance(total_count, bool) or not isinstance(total_count, int) or total_count < 1:
        raise ValidationError(f"total_count 必须是 >= 1 的整数，当前值: {total_count!r}")
    if max_pages is not None and (isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1):
        raise ValidationError(f"max_pages 必须是 >= 1 的整数，当前值: {max_pages!r}")
    if max_budget_usd is not None and (isinstance(max_budget_usd, bool) or max_budget_usd < 0):
        raise ValidationError(f"max_budget_usd 必须是 >= 0 的数字，当前值: {max_budget_usd!r}")
    if max_consecutive_duplicate_pages < 1:
        raise ValidationError("max_consecutive_duplicate_pages 必须 >= 1")

    base_params: dict[str, Any] = {
        "keyword": tag,
        "sort": sort,
        "page": 1,
        "page_size": page_size,
        "note_type": note_type,
        "note_range": note_range,
        "note_time": note_time,
    }
    first_page_input = build_run_input("search", base_params)

    effective_per_page = min(page_size, UPSTREAM_EFFECTIVE_PAGE_SIZE)
    nominal_pages = math.ceil(total_count / effective_per_page)
    if max_pages is not None:
        resolved_max_pages = max_pages
    else:
        # Allow a buffer so partial pages or slight cross-page overlap can still reach total_count.
        dup_buffer = max(2, math.ceil(nominal_pages * 0.1))
        resolved_max_pages = nominal_pages + dup_buffer

    return first_page_input, resolved_max_pages


def plan_search_workflow(
    *,
    tag: str,
    sort: str = "最多点赞",
    total_count: int = 10000,
    page_size: int = 20,
    note_type: str = "不限",
    note_range: str = "不限",
    note_time: str = "不限",
    max_pages: int | None = None,
    max_budget_usd: float | None = None,
    max_consecutive_duplicate_pages: int = 1,
    actor_id: str = DEFAULT_ACTOR_ID,
) -> dict[str, Any]:
    """Validate inputs and return a zero-cost execution & budget plan."""
    first_page_input, resolved_max_pages = _validate_workflow_inputs(
        tag=tag,
        sort=sort,
        total_count=total_count,
        page_size=page_size,
        note_type=note_type,
        note_range=note_range,
        note_time=note_time,
        max_pages=max_pages,
        max_budget_usd=max_budget_usd,
        max_consecutive_duplicate_pages=max_consecutive_duplicate_pages,
    )
    unit_cost = ESTIMATED_COST_USD["search"]
    effective_per_page = min(page_size, UPSTREAM_EFFECTIVE_PAGE_SIZE)
    nominal_pages = math.ceil(total_count / effective_per_page)

    return {
        "actor_id": actor_id,
        "tag": first_page_input["keyword"],
        "sort": first_page_input["sort"],
        "total_count": total_count,
        "page_size": page_size,
        "effective_page_size_assumption": effective_per_page,
        "nominal_pages_for_total_count": nominal_pages,
        "max_pages_cap": resolved_max_pages,
        "unit_cost_usd": unit_cost,
        "nominal_cost_usd": round(nominal_pages * unit_cost, 4),
        "max_possible_cost_usd": round(resolved_max_pages * unit_cost, 4),
        "max_budget_usd": max_budget_usd,
        "early_stop_rules": [
            "empty_page: 任意页返回 0 条结果时立刻停止并返回已有数据",
            f"no_new_notes: 连续 {max_consecutive_duplicate_pages} 页新增去重笔记为 0 时立刻停止",
            "has_more_false: 分页信息返回 has_more=false 时立刻停止",
            f"reached_total_count: 累计去重笔记达到 {total_count} 条时立刻停止",
            "budget_limit_reached: 若设置 max_budget_usd，达到预算上限前停止",
        ],
        "first_page_run_input": first_page_input,
    }


def _rank_notes_for_sort(
    notes_in_order: list[dict[str, Any]],
    *,
    sort: str,
    total_count: int,
) -> list[dict[str, Any]]:
    if sort == "最多点赞":
        ordered = sorted(
            notes_in_order,
            key=lambda n: (n["liked_count"], n["collected_count"], n["comment_count"]),
            reverse=True,
        )
    elif sort == "最多收藏":
        ordered = sorted(
            notes_in_order,
            key=lambda n: (n["collected_count"], n["liked_count"], n["comment_count"]),
            reverse=True,
        )
    elif sort == "最多评论":
        ordered = sorted(
            notes_in_order,
            key=lambda n: (n["comment_count"], n["liked_count"], n["collected_count"]),
            reverse=True,
        )
    else:
        ordered = list(notes_in_order)

    trimmed = ordered[:total_count]
    return [{"rank": idx, **note} for idx, note in enumerate(trimmed, start=1)]


def _checkpoint_file(checkpoint_dir: Path, page: int) -> Path:
    return checkpoint_dir / f"page_{page:04d}.json"


def _load_checkpoint_page(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def _save_checkpoint_page(path: Path, page: int, result: RunResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "page": page,
        "run_id": result.run_id,
        "status": result.status,
        "actual_charge_usd": result.actual_charge_usd,
        "pagination": result.pagination,
        "items": result.items,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _matches_tag_strictly(raw_item: dict[str, Any], norm: dict[str, Any], tag: str) -> bool:
    needle = tag.strip().lower()
    if not needle:
        return True
    raw_data = raw_item.get("data") if isinstance(raw_item.get("data"), dict) else raw_item
    if isinstance(raw_data, dict) and isinstance(raw_data.get("note_card"), dict):
        raw_data = {**raw_data, **raw_data["note_card"]}
    title = str((raw_data.get("title") if isinstance(raw_data, dict) else None) or norm.get("title") or "")
    desc = str((raw_data.get("desc") if isinstance(raw_data, dict) else None) or "")
    haystack = f"{title}\n{desc}".lower()
    return needle in haystack


def search_notes_workflow(
    *,
    tag: str,
    sort: str = "最多点赞",
    total_count: int = 10000,
    page_size: int = 20,
    note_type: str = "不限",
    note_range: str = "不限",
    note_time: str = "不限",
    max_pages: int | None = None,
    max_budget_usd: float | None = None,
    max_consecutive_duplicate_pages: int = 1,
    strict_match: bool = False,
    checkpoint_dir: Path | str | None = None,
    output_json: Path | str | None = None,
    output_csv: Path | str | None = None,
    include_raw: bool = True,
    client: XhsApifyClient | None = None,
    token: str | None = None,
    actor_id: str = DEFAULT_ACTOR_ID,
    mock: bool = False,
    timeout_secs: int | None = None,
    on_page: Callable[[PageProgress], None] | None = None,
) -> SearchWorkflowResult:
    """Paginate single-keyword Xiaohongshu search with strict caps, deduplication, and early stop."""
    first_page_input, resolved_max_pages = _validate_workflow_inputs(
        tag=tag,
        sort=sort,
        total_count=total_count,
        page_size=page_size,
        note_type=note_type,
        note_range=note_range,
        note_time=note_time,
        max_pages=max_pages,
        max_budget_usd=max_budget_usd,
        max_consecutive_duplicate_pages=max_consecutive_duplicate_pages,
    )

    resolved_client = client or XhsApifyClient(token=token, actor_id=actor_id, mock=mock)
    ckpt_dir = Path(checkpoint_dir) if checkpoint_dir is not None else None
    unit_cost = ESTIMATED_COST_USD["search"]

    notes_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    seen_raw_ids: set[str] = set()
    page_logs: list[PageProgress] = []
    run_ids: list[str] = []

    raw_records_returned = 0
    pages_fetched = 0
    pages_from_checkpoint = 0
    actual_cost_usd = 0.0
    estimated_cost_usd = 0.0
    consecutive_dup_pages = 0
    stop_reason = "max_pages_reached"
    stopped_at_page = 0
    error_message: str | None = None

    search_id = ""
    session_id = ""

    for page in range(1, resolved_max_pages + 1):
        ckpt_data = _load_checkpoint_page(_checkpoint_file(ckpt_dir, page)) if ckpt_dir else None

        if ckpt_data is not None:
            items = ckpt_data.get("items") if isinstance(ckpt_data.get("items"), list) else []
            pagination = ckpt_data.get("pagination") if isinstance(ckpt_data.get("pagination"), dict) else {}
            run_id = ckpt_data.get("run_id")
            charge = ckpt_data.get("actual_charge_usd")
            from_ckpt = True
            pages_from_checkpoint += 1
        else:
            if max_budget_usd is not None and not resolved_client.mock:
                projected = max(actual_cost_usd, estimated_cost_usd) + unit_cost
                if projected > max_budget_usd + 1e-9:
                    stop_reason = "budget_limit_reached"
                    stopped_at_page = page - 1
                    break

            params: dict[str, Any] = {
                "keyword": first_page_input["keyword"],
                "sort": first_page_input["sort"],
                "page": page,
                "page_size": page_size,
                "note_type": note_type,
                "note_range": note_range,
                "note_time": note_time,
            }
            if search_id:
                params["search_id"] = search_id
            if session_id:
                params["session_id"] = session_id

            try:
                res = resolved_client.run_once(
                    "search",
                    params,
                    timeout_secs=timeout_secs,
                )
            except Exception as exc:
                stop_reason = "api_error"
                stopped_at_page = page
                error_message = f"Page {page}: {type(exc).__name__}: {exc}"
                break

            items = res.items
            pagination = res.pagination
            run_id = res.run_id
            charge = res.actual_charge_usd
            from_ckpt = False
            if ckpt_dir is not None:
                _save_checkpoint_page(_checkpoint_file(ckpt_dir, page), page, res)

        pages_fetched += 1
        stopped_at_page = page
        if run_id:
            run_ids.append(str(run_id))

        # Empty or failed pages are not charged by EveryInfra.
        if items and not resolved_client.mock:
            estimated_cost_usd += unit_cost
        if charge is not None and charge > 0:
            actual_cost_usd += float(charge)
        elif items and not resolved_client.mock and charge in (None, 0.0):
            # Apify PPE billing can settle a couple seconds after .call() returns.
            actual_cost_usd += unit_cost

        raw_records_returned += len(items)

        new_unique = 0
        new_raw_unique = 0
        for raw_item in items:
            norm = normalize_search_note(raw_item, include_raw=include_raw)
            nid = norm["note_id"]
            if not nid:
                continue
            if nid not in seen_raw_ids:
                seen_raw_ids.add(nid)
                new_raw_unique += 1
            if strict_match and not _matches_tag_strictly(raw_item, norm, first_page_input["keyword"]):
                continue
            existing = notes_by_id.get(nid)
            if existing is None:
                notes_by_id[nid] = norm
                ordered_ids.append(nid)
                new_unique += 1
            elif norm["liked_count"] > existing["liked_count"]:
                notes_by_id[nid] = norm

        has_more_val = pagination.get("has_more") if isinstance(pagination, dict) else None
        progress = PageProgress(
            page=page,
            returned_count=len(items),
            new_unique_count=new_unique,
            cumulative_unique=len(notes_by_id),
            run_id=str(run_id) if run_id else None,
            from_checkpoint=from_ckpt,
            charge_usd=charge,
            has_more=has_more_val if isinstance(has_more_val, bool) else None,
        )
        page_logs.append(progress)
        if on_page is not None:
            on_page(progress)

        if isinstance(pagination, dict):
            if pagination.get("search_id"):
                search_id = str(pagination["search_id"])
            if pagination.get("session_id"):
                session_id = str(pagination["session_id"])

        # Immediate early-stop checks in priority order
        if len(items) == 0:
            stop_reason = "empty_page"
            break

        if len(notes_by_id) >= total_count:
            stop_reason = "reached_total_count"
            break

        if new_raw_unique == 0:
            consecutive_dup_pages += 1
            if consecutive_dup_pages >= max_consecutive_duplicate_pages:
                stop_reason = "no_new_notes"
                break
        else:
            consecutive_dup_pages = 0

        if has_more_val is False:
            stop_reason = "has_more_false"
            break

    notes_in_order = [notes_by_id[nid] for nid in ordered_ids]
    ranked_notes = _rank_notes_for_sort(
        notes_in_order,
        sort=first_page_input["sort"],
        total_count=total_count,
    )

    out_json_str: str | None = None
    out_csv_str: str | None = None

    result = SearchWorkflowResult(
        tag=first_page_input["keyword"],
        sort=first_page_input["sort"],
        total_count=total_count,
        page_size=page_size,
        note_type=note_type,
        note_time=note_time,
        note_range=note_range,
        max_pages=resolved_max_pages,
        pages_fetched=pages_fetched,
        pages_from_checkpoint=pages_from_checkpoint,
        stopped_at_page=stopped_at_page,
        stop_reason=stop_reason,
        raw_records_returned=raw_records_returned,
        unique_notes_count=len(notes_by_id),
        returned_notes_count=len(ranked_notes),
        estimated_cost_usd=round(estimated_cost_usd, 4),
        actual_cost_usd=round(actual_cost_usd, 4),
        notes=ranked_notes,
        page_logs=page_logs,
        run_ids=run_ids,
        error=error_message,
        is_mock=resolved_client.mock,
    )

    if output_json is not None:
        json_path = Path(output_json)
        metadata = {
            **result.to_summary_dict(),
            "actor_id": resolved_client.actor_id,
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        write_notes_json(ranked_notes, json_path, metadata=metadata)
        out_json_str = str(json_path)
        result.output_json = out_json_str

    if output_csv is not None:
        csv_path = Path(output_csv)
        write_notes_csv(ranked_notes, csv_path, utf8_bom=True)
        out_csv_str = str(csv_path)
        result.output_csv = out_csv_str

    return result


def execute_search_notes_tool(
    arguments: dict[str, Any],
    *,
    client: XhsApifyClient | None = None,
    token: str | None = None,
    actor_id: str = DEFAULT_ACTOR_ID,
    mock: bool = False,
    max_inline_notes: int | None = 50,
) -> dict[str, Any]:
    """Execute the `xhs_search_notes_workflow` tool call from a JSON arguments dict."""
    if not isinstance(arguments, dict):
        raise ValidationError("tool arguments 必须是 JSON 对象（dict）。")

    tag = arguments.get("tag") if arguments.get("tag") not in (None, "") else arguments.get("keyword")
    if not isinstance(tag, str) or not tag.strip():
        raise ValidationError("缺少必填参数 'tag'（搜索标签/关键词）。")

    sort = str(arguments.get("sort") or "最多点赞")
    total_count = arguments.get("total_count", 10000)
    page_size = arguments.get("page_size", 20)
    note_type = str(arguments.get("note_type") or "不限")
    note_range = str(arguments.get("note_range") or "不限")
    note_time = str(arguments.get("note_time") or "不限")
    max_pages = arguments.get("max_pages")
    max_budget_usd = arguments.get("max_budget_usd")
    max_dup_pages = int(arguments.get("max_consecutive_duplicate_pages", 1))
    strict_match = bool(arguments.get("strict_match", False))
    dry_run = bool(arguments.get("dry_run", False))

    if dry_run:
        return {
            "tool": SEARCH_NOTES_TOOL_NAME,
            "dry_run": True,
            "plan": plan_search_workflow(
                tag=tag,
                sort=sort,
                total_count=total_count,
                page_size=page_size,
                note_type=note_type,
                note_range=note_range,
                note_time=note_time,
                max_pages=max_pages,
                max_budget_usd=max_budget_usd,
                max_consecutive_duplicate_pages=max_dup_pages,
                actor_id=actor_id,
            ),
        }

    wf_result = search_notes_workflow(
        tag=tag,
        sort=sort,
        total_count=total_count,
        page_size=page_size,
        note_type=note_type,
        note_range=note_range,
        note_time=note_time,
        max_pages=max_pages,
        max_budget_usd=max_budget_usd,
        max_consecutive_duplicate_pages=max_dup_pages,
        strict_match=strict_match,
        checkpoint_dir=arguments.get("checkpoint_dir"),
        output_json=arguments.get("output_json"),
        output_csv=arguments.get("output_csv"),
        include_raw=bool(arguments.get("include_raw", False)),
        client=client,
        token=token,
        actor_id=actor_id,
        mock=mock,
    )
    return {
        "tool": SEARCH_NOTES_TOOL_NAME,
        "dry_run": False,
        **wf_result.to_dict(max_inline_notes=max_inline_notes),
    }
