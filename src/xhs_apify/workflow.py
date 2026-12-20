"""Xiaohongshu search workflow (single-keyword + heat-ranked expansion) and LLM tool-call wrapper."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .client import RunResult, XhsApifyClient
from .exporter import (
    _prefer_note,
    canonicalize_note_id,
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

# Default per-keyword page cap when keyword expansion is enabled, preventing a single keyword
# from burning budget on deep low-yield pages before trying fresher expanded keywords.
DEFAULT_EXPANDED_PAGES_PER_KEYWORD = 25

_HASHTAG_RE = re.compile(r"#([^\s#\[\].,!?，。！？|｜/]+)")

_XHS_FACETS: tuple[str, ...] = (
    "citywalk",
    "路线",
    "攻略",
    "拍照",
    "打卡",
    "美食",
    "探店",
    "咖啡",
    "秋天",
    "冬天",
    "雪景",
    "逛吃",
    "漫步",
    "摄影",
    "四合院",
    "小众",
    "推荐",
    "避雷",
    "民宿",
    "穿搭",
)

_FALLBACK_FACETS: tuple[str, ...] = (
    "攻略",
    "拍照",
    "打卡",
    "路线",
    "citywalk",
    "美食",
    "探店",
    "推荐",
)

_PHRASE_NOISE_CHARS = set("的了是在有和与就也都还最很太好真爱美逛去进出到从把被让给向往看拍走来条个些这那小大里天季夜日")

SEARCH_NOTES_TOOL_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": SEARCH_NOTES_TOOL_NAME,
        "description": (
            "按标签/关键词分页采集小红书搜索笔记，支持排序方式、目标总数上限与每页条数；"
            "自动按 note_id 去重，并在遇到空页、无新增去重笔记、has_more=false、达到 total_count 上限"
            "或触发预算上限时立即停止并返回已采集结果。开启 expand_keywords 开关后，若主词未凑够 total_count，"
            "会自动从主词笔记中挖掘扩展词并按热度从高到低依次补充搜索直至凑够，每条结果均记录 search_keyword。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tag": {
                    "type": "string",
                    "description": "主搜索标签或关键词，例如 '北京胡同'。",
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
                "expand_keywords": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "关键词自动扩展开关（默认 false）。开启后若主词未凑够 total_count，"
                        "会自动扩展相关词并按热度从高到低依次搜索，凑够 total_count 立刻停止。"
                    ),
                },
                "max_expanded_keywords": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 10,
                    "description": "开启 expand_keywords 时最多尝试的扩展词数量（默认 10）。",
                },
                "max_pages_per_keyword": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "可选：开启扩展时每个词最多翻页数（不传则默认单词最多 25 页）。",
                },
                "expansion_heat_probe": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "开启 expand_keywords 时的实时热度探测开关（默认 false）："
                        "若为 true，先抓各候选扩展词第 1 页（保留全部结果不浪费），按真实第 1 页总互动热度重排后再深翻。"
                    ),
                },
                "extra_keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：额外指定的扩展关键词列表，将与自动扩展词合并去重。",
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
                    "description": "可选：本次工作流总计硬性最大翻页上限；不传时根据 total_count 自动推算。",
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
                    "description": "可选：单个词连续多少页新增去重笔记为 0 时触发早停（默认 1）。",
                },
                "strict_match": {
                    "type": "boolean",
                    "default": False,
                    "description": "可选：是否只保留标题或正文严格包含当前搜索词的笔记（默认 false，保留小红书原生语义/近义词召回）。",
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
                    "description": "可选：导出结果 CSV 文件路径（UTF-8 BOM，含 search_keyword 列）。",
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
class ExpandedKeyword:
    keyword: str
    heat_score: int
    seed_freq: int = 0
    seed_total_likes: int = 0
    seed_total_engagement: int = 0
    live_page1_heat: int | None = None
    sources: list[str] = field(default_factory=list)
    pages_fetched: int = 0
    new_unique_notes: int = 0
    stop_reason: str | None = None


@dataclass
class PageProgress:
    page: int
    returned_count: int
    new_unique_count: int
    cumulative_unique: int
    keyword: str = ""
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
    expand_keywords: bool = False
    searched_keywords: list[str] = field(default_factory=list)
    expanded_candidates: list[dict[str, Any]] = field(default_factory=list)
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
            "expand_keywords": self.expand_keywords,
            "searched_keywords": self.searched_keywords,
            "expanded_candidates": self.expanded_candidates,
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


def _extract_raw_title_desc(note: dict[str, Any]) -> tuple[str, str]:
    raw = note.get("raw")
    raw_data = raw.get("data") if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
    if isinstance(raw_data, dict) and isinstance(raw_data.get("note_card"), dict):
        raw_data = {**raw_data, **raw_data["note_card"]}
    if isinstance(raw_data, dict):
        title = str(raw_data.get("title") or note.get("title") or "")
        desc = str(raw_data.get("desc") or "")
        return title, desc
    return str(note.get("title") or ""), str(note.get("desc") or "")


def expand_keywords_by_heat(
    seed_tag: str,
    seed_notes: list[dict[str, Any]],
    *,
    max_keywords: int = 10,
    extra_keywords: list[str] | None = None,
) -> list[ExpandedKeyword]:
    """Automatically mine related search keywords from seed notes and rank them by heat descending."""
    seed = seed_tag.strip()
    if not seed or max_keywords < 1:
        return []

    core_suffix = seed[-2:] if len(seed) >= 4 else seed
    stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"freq": 0, "likes": 0, "eng": 0, "sources": set()}
    )

    phrase_re = (
        re.compile(rf"([\u4e00-\u9fff]{{1,4}}{re.escape(core_suffix)})")
        if len(core_suffix) == 2 and all("\u4e00" <= ch <= "\u9fff" for ch in core_suffix)
        else None
    )

    for note in seed_notes:
        title, desc = _extract_raw_title_desc(note)
        full_text = f"{title}\n{desc}"
        low_text = full_text.lower()

        likes = int(note.get("liked_count") or 0)
        collects = int(note.get("collected_count") or 0)
        comments = int(note.get("comment_count") or 0)
        # Cap per-note engagement contribution so one outlier post doesn't hijack expansion.
        eng = min(likes + collects + comments, 50_000)

        # 1. Co-occurring relevant hashtags
        for raw_tag in set(_HASHTAG_RE.findall(full_text)):
            tag_clean = raw_tag.replace("[话题]", "").strip()
            if not tag_clean or tag_clean == seed or len(tag_clean) < 3 or len(tag_clean) > 14:
                continue
            if seed in tag_clean or (core_suffix in tag_clean and len(tag_clean) >= 4):
                entry = stats[tag_clean]
                entry["freq"] += 1
                entry["likes"] += likes
                entry["eng"] += eng
                entry["sources"].add("hashtag")

        # 2. Clean domain compound phrases ending with core_suffix (e.g. 五道营胡同, 东四胡同, 老北京胡同)
        if phrase_re is not None:
            for match in set(phrase_re.findall(full_text)):
                cand = match.split("的")[-1].strip()
                if not cand or cand == seed or len(cand) < 3:
                    continue
                prefix = cand[: -len(core_suffix)]
                if not prefix or any(ch in _PHRASE_NOISE_CHARS for ch in prefix):
                    continue
                entry = stats[cand]
                entry["freq"] += 1
                entry["likes"] += likes
                entry["eng"] += eng
                entry["sources"].add("phrase")

        # 3. High-intent Xiaohongshu facets co-occurring in seed notes -> seed + facet
        for facet in _XHS_FACETS:
            if facet in low_text:
                cand = f"{seed}{facet}"
                if cand == seed:
                    continue
                entry = stats[cand]
                entry["freq"] += 1
                entry["likes"] += likes
                entry["eng"] += eng
                entry["sources"].add("facet")

    # Add caller-provided custom keywords (scored against seed corpus if mentioned, with priority bonus)
    if extra_keywords:
        for idx, raw_kw in enumerate(extra_keywords):
            kw = str(raw_kw).strip()
            if not kw or kw == seed:
                continue
            entry = stats[kw]
            entry["sources"].add("custom")
            # Ensure custom keywords are retained even if freq < 2 in seed notes
            if entry["freq"] == 0:
                entry["freq"] = 1
                entry["eng"] = max(entry["eng"], max(1, 500 - idx * 10))

    min_freq = 2 if len(seed_notes) >= 15 else 1
    candidates: list[ExpandedKeyword] = []
    for kw, s in stats.items():
        if s["freq"] < min_freq and "custom" not in s["sources"]:
            continue
        heat = int(s["freq"] * 1000 + s["eng"])
        candidates.append(
            ExpandedKeyword(
                keyword=kw,
                heat_score=heat,
                seed_freq=int(s["freq"]),
                seed_total_likes=int(s["likes"]),
                seed_total_engagement=int(s["eng"]),
                sources=sorted(s["sources"]),
            )
        )

    candidates.sort(key=lambda c: (c.heat_score, c.seed_freq, c.seed_total_likes), reverse=True)

    # Fallback templates if seed corpus was sparse and produced fewer than max_keywords
    existing_kws = {seed} | {c.keyword for c in candidates}
    if len(candidates) < max_keywords:
        for rank_idx, facet in enumerate(_FALLBACK_FACETS):
            cand = f"{seed}{facet}"
            if cand in existing_kws:
                continue
            existing_kws.add(cand)
            candidates.append(
                ExpandedKeyword(
                    keyword=cand,
                    heat_score=max(1, 100 - rank_idx * 10),
                    seed_freq=0,
                    seed_total_likes=0,
                    seed_total_engagement=0,
                    sources=["fallback"],
                )
            )
            if len(candidates) >= max_keywords:
                break

    return candidates[:max_keywords]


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
    expand_keywords: bool = False,
    max_expanded_keywords: int = 10,
    max_pages_per_keyword: int | None = None,
) -> tuple[dict[str, Any], int]:
    if isinstance(total_count, bool) or not isinstance(total_count, int) or total_count < 1:
        raise ValidationError(f"total_count 必须是 >= 1 的整数，当前值: {total_count!r}")
    if max_pages is not None and (isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1):
        raise ValidationError(f"max_pages 必须是 >= 1 的整数，当前值: {max_pages!r}")
    if max_budget_usd is not None and (isinstance(max_budget_usd, bool) or max_budget_usd < 0):
        raise ValidationError(f"max_budget_usd 必须是 >= 0 的数字，当前值: {max_budget_usd!r}")
    if max_consecutive_duplicate_pages < 1:
        raise ValidationError("max_consecutive_duplicate_pages 必须 >= 1")
    if isinstance(max_expanded_keywords, bool) or not isinstance(max_expanded_keywords, int) or max_expanded_keywords < 1:
        raise ValidationError(f"max_expanded_keywords 必须是 >= 1 的整数，当前值: {max_expanded_keywords!r}")
    if max_pages_per_keyword is not None and (
        isinstance(max_pages_per_keyword, bool) or not isinstance(max_pages_per_keyword, int) or max_pages_per_keyword < 1
    ):
        raise ValidationError(f"max_pages_per_keyword 必须是 >= 1 的整数，当前值: {max_pages_per_keyword!r}")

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
        if expand_keywords:
            resolved_max_pages = max(resolved_max_pages, nominal_pages + dup_buffer + max_expanded_keywords * 2)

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
    expand_keywords: bool = False,
    max_expanded_keywords: int = 10,
    max_pages_per_keyword: int | None = None,
    expansion_heat_probe: bool = False,
    extra_keywords: list[str] | None = None,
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
        expand_keywords=expand_keywords,
        max_expanded_keywords=max_expanded_keywords,
        max_pages_per_keyword=max_pages_per_keyword,
    )
    unit_cost = ESTIMATED_COST_USD["search"]
    effective_per_page = min(page_size, UPSTREAM_EFFECTIVE_PAGE_SIZE)
    nominal_pages = math.ceil(total_count / effective_per_page)

    early_stop_rules = [
        "empty_page: 任意页返回 0 条结果时立刻停止该词（或整个单关键词流程）",
        f"no_new_notes: 单关键词连续 {max_consecutive_duplicate_pages} 页新增去重笔记为 0 时立刻停止该词",
        "has_more_false: 分页信息返回 has_more=false 时立刻停止该词",
        f"reached_total_count: 全局去重笔记达到 {total_count} 条时立刻停止（凑够即停）",
        "budget_limit_reached: 若设置 max_budget_usd，达到预算上限前停止",
    ]
    if expand_keywords:
        probe_desc = (
            "先抓各候选词第 1 页测真实热度并保留数据，按第 1 页互动总热度从高到低深翻"
            if expansion_heat_probe
            else "按主词结果中的话题/高频短语/场景热度从高到低依次扩展搜索"
        )
        early_stop_rules.append(
            f"expand_keywords: 主词未凑够 {total_count} 条时自动扩展最多 {max_expanded_keywords} 个词（{probe_desc}）"
        )

    return {
        "actor_id": actor_id,
        "tag": first_page_input["keyword"],
        "sort": first_page_input["sort"],
        "total_count": total_count,
        "page_size": page_size,
        "expand_keywords": expand_keywords,
        "max_expanded_keywords": max_expanded_keywords if expand_keywords else 0,
        "max_pages_per_keyword": (
            max_pages_per_keyword or DEFAULT_EXPANDED_PAGES_PER_KEYWORD if expand_keywords else resolved_max_pages
        ),
        "expansion_heat_probe": expansion_heat_probe if expand_keywords else False,
        "extra_keywords": list(extra_keywords or []),
        "effective_page_size_assumption": effective_per_page,
        "nominal_pages_for_total_count": nominal_pages,
        "max_pages_cap": resolved_max_pages,
        "unit_cost_usd": unit_cost,
        "nominal_cost_usd": round(nominal_pages * unit_cost, 4),
        "max_possible_cost_usd": round(resolved_max_pages * unit_cost, 4),
        "max_budget_usd": max_budget_usd,
        "early_stop_rules": early_stop_rules,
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


def _checkpoint_file(checkpoint_dir: Path, keyword: str, page: int, *, is_primary: bool) -> Path:
    if is_primary:
        return checkpoint_dir / f"page_{page:04d}.json"
    digest = hashlib.sha1(keyword.encode("utf-8")).hexdigest()[:10]
    return checkpoint_dir / f"kw_{digest}" / f"page_{page:04d}.json"


def _load_checkpoint_page(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def _save_checkpoint_page(path: Path, keyword: str, page: int, result: RunResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "keyword": keyword,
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
    expand_keywords: bool = False,
    max_expanded_keywords: int = 10,
    max_pages_per_keyword: int | None = None,
    expansion_heat_probe: bool = False,
    extra_keywords: list[str] | None = None,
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
    """Paginate Xiaohongshu search with strict caps, deduplication, early stop, and optional heat-ordered keyword expansion."""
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
        expand_keywords=expand_keywords,
        max_expanded_keywords=max_expanded_keywords,
        max_pages_per_keyword=max_pages_per_keyword,
    )

    resolved_client = client or XhsApifyClient(token=token, actor_id=actor_id, mock=mock)
    ckpt_dir = Path(checkpoint_dir) if checkpoint_dir is not None else None
    unit_cost = ESTIMATED_COST_USD["search"]
    primary_keyword = first_page_input["keyword"]

    notes_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    seen_raw_ids: set[str] = set()
    page_logs: list[PageProgress] = []
    run_ids: list[str] = []
    searched_keywords: list[str] = []

    state: dict[str, Any] = {
        "raw_records_returned": 0,
        "pages_fetched": 0,
        "pages_from_checkpoint": 0,
        "actual_cost_usd": 0.0,
        "estimated_cost_usd": 0.0,
        "stopped_at_page": 0,
        "stop_reason": "max_pages_reached",
        "error": None,
        "global_stop": False,
    }

    def _run_keyword_pages(
        keyword: str,
        *,
        is_primary: bool,
        start_page: int,
        end_page: int,
        session_state: dict[str, str],
    ) -> tuple[str, int, int, int]:
        """Fetch pages [start_page..end_page] for one keyword.

        Returns (kw_stop_reason, pages_run, new_unique_added, page1_live_heat).
        """
        if keyword not in searched_keywords:
            searched_keywords.append(keyword)

        kw_seen_raw: set[str] = set()
        consecutive_dup_pages = 0
        kw_pages_run = 0
        kw_new_unique = 0
        kw_stop_reason = "max_pages_reached"
        page1_live_heat = 0

        for page in range(start_page, end_page + 1):
            if state["pages_fetched"] >= resolved_max_pages:
                kw_stop_reason = "max_pages_reached"
                state["stop_reason"] = "max_pages_reached"
                state["global_stop"] = True
                break

            ckpt_path = _checkpoint_file(ckpt_dir, keyword, page, is_primary=is_primary) if ckpt_dir else None
            ckpt_data = _load_checkpoint_page(ckpt_path) if ckpt_path else None

            if ckpt_data is not None:
                items = ckpt_data.get("items") if isinstance(ckpt_data.get("items"), list) else []
                pagination = ckpt_data.get("pagination") if isinstance(ckpt_data.get("pagination"), dict) else {}
                run_id = ckpt_data.get("run_id")
                charge = ckpt_data.get("actual_charge_usd")
                from_ckpt = True
                state["pages_from_checkpoint"] += 1
            else:
                if max_budget_usd is not None and not resolved_client.mock:
                    projected = max(state["actual_cost_usd"], state["estimated_cost_usd"]) + unit_cost
                    if projected > max_budget_usd + 1e-9:
                        kw_stop_reason = "budget_limit_reached"
                        state["stop_reason"] = "budget_limit_reached"
                        state["stopped_at_page"] = page - 1 if is_primary else state["stopped_at_page"]
                        state["global_stop"] = True
                        break

                params: dict[str, Any] = {
                    "keyword": keyword,
                    "sort": first_page_input["sort"],
                    "page": page,
                    "page_size": page_size,
                    "note_type": note_type,
                    "note_range": note_range,
                    "note_time": note_time,
                }
                if session_state.get("search_id"):
                    params["search_id"] = session_state["search_id"]
                if session_state.get("session_id"):
                    params["session_id"] = session_state["session_id"]

                try:
                    res = resolved_client.run_once(
                        "search",
                        params,
                        timeout_secs=timeout_secs,
                    )
                except Exception as exc:
                    kw_stop_reason = "api_error"
                    state["stop_reason"] = "api_error"
                    state["stopped_at_page"] = page
                    state["error"] = f"[{keyword}] Page {page}: {type(exc).__name__}: {exc}"
                    state["global_stop"] = True
                    break

                items = res.items
                pagination = res.pagination
                run_id = res.run_id
                charge = res.actual_charge_usd
                from_ckpt = False
                if ckpt_path is not None:
                    _save_checkpoint_page(ckpt_path, keyword, page, res)

            state["pages_fetched"] += 1
            state["stopped_at_page"] = page
            kw_pages_run += 1
            if run_id:
                run_ids.append(str(run_id))

            # Empty or failed pages are not charged by EveryInfra.
            if items and not resolved_client.mock:
                state["estimated_cost_usd"] += unit_cost
            if charge is not None and charge > 0:
                state["actual_cost_usd"] += float(charge)
            elif items and not resolved_client.mock and charge in (None, 0.0):
                # Apify PPE billing can settle a couple seconds after .call() returns.
                state["actual_cost_usd"] += unit_cost

            state["raw_records_returned"] += len(items)

            new_unique = 0
            new_raw_unique = 0
            page_eng_sum = 0
            for raw_item in items:
                norm = normalize_search_note(
                    raw_item,
                    include_raw=include_raw,
                    search_keyword=keyword,
                )
                nid = norm["note_id"]
                if not nid:
                    continue
                canon_id = canonicalize_note_id(nid)
                page_eng_sum += norm["liked_count"] + norm["collected_count"] + norm["comment_count"]
                if canon_id not in seen_raw_ids:
                    seen_raw_ids.add(canon_id)
                    new_raw_unique += 1
                kw_seen_raw.add(canon_id)

                if strict_match and not _matches_tag_strictly(raw_item, norm, keyword):
                    continue

                existing = notes_by_id.get(canon_id)
                if existing is None:
                    norm["matched_keywords"] = [keyword]
                    notes_by_id[canon_id] = norm
                    ordered_ids.append(canon_id)
                    new_unique += 1
                    kw_new_unique += 1
                else:
                    matched = existing.setdefault("matched_keywords", [existing.get("search_keyword") or keyword])
                    if keyword not in matched:
                        matched.append(keyword)
                    if _prefer_note(norm, existing):
                        norm["search_keyword"] = existing.get("search_keyword") or keyword
                        norm["matched_keywords"] = matched
                        notes_by_id[canon_id] = norm

            if page == 1:
                page1_live_heat = page_eng_sum

            has_more_val = pagination.get("has_more") if isinstance(pagination, dict) else None
            progress = PageProgress(
                page=page,
                returned_count=len(items),
                new_unique_count=new_unique,
                cumulative_unique=len(notes_by_id),
                keyword=keyword,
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
                    session_state["search_id"] = str(pagination["search_id"])
                if pagination.get("session_id"):
                    session_state["session_id"] = str(pagination["session_id"])

            if len(items) == 0:
                kw_stop_reason = "empty_page"
                break

            if len(notes_by_id) >= total_count:
                kw_stop_reason = "reached_total_count"
                state["stop_reason"] = "reached_total_count"
                state["global_stop"] = True
                break

            if new_raw_unique == 0:
                consecutive_dup_pages += 1
                if consecutive_dup_pages >= max_consecutive_duplicate_pages:
                    kw_stop_reason = "no_new_notes"
                    break
            else:
                consecutive_dup_pages = 0

            if has_more_val is False:
                kw_stop_reason = "has_more_false"
                break

        return kw_stop_reason, kw_pages_run, kw_new_unique, page1_live_heat

    # Step 1: Run primary seed keyword
    per_kw_cap = (
        max_pages_per_keyword
        if max_pages_per_keyword is not None
        else (min(resolved_max_pages, DEFAULT_EXPANDED_PAGES_PER_KEYWORD) if expand_keywords else resolved_max_pages)
    )
    primary_session: dict[str, str] = {}
    primary_stop, _, _, _ = _run_keyword_pages(
        primary_keyword,
        is_primary=True,
        start_page=1,
        end_page=per_kw_cap,
        session_state=primary_session,
    )
    if not state["global_stop"]:
        state["stop_reason"] = primary_stop

    # Step 2: Optional automatic keyword expansion ranked from highest heat to lowest heat
    expanded_candidates: list[ExpandedKeyword] = []
    if expand_keywords and not state["global_stop"] and len(notes_by_id) < total_count:
        seed_notes = [notes_by_id[nid] for nid in ordered_ids]
        expanded_candidates = expand_keywords_by_heat(
            primary_keyword,
            seed_notes,
            max_keywords=max_expanded_keywords,
            extra_keywords=extra_keywords,
        )

        if expanded_candidates:
            cand_sessions: dict[str, dict[str, str]] = {c.keyword: {} for c in expanded_candidates}

            if expansion_heat_probe:
                # Phase A: Fetch Page 1 of every candidate to measure real live heat (keeping all notes)
                for cand in expanded_candidates:
                    if state["global_stop"] or len(notes_by_id) >= total_count:
                        break
                    kw_stop, kw_pages, kw_new, p1_heat = _run_keyword_pages(
                        cand.keyword,
                        is_primary=False,
                        start_page=1,
                        end_page=1,
                        session_state=cand_sessions[cand.keyword],
                    )
                    cand.pages_fetched += kw_pages
                    cand.new_unique_notes += kw_new
                    cand.live_page1_heat = p1_heat
                    cand.stop_reason = kw_stop

                # Phase B: Re-rank strictly descending by live Page-1 heat and deep-paginate remaining pages
                if not state["global_stop"] and len(notes_by_id) < total_count:
                    expanded_candidates.sort(
                        key=lambda c: (
                            c.live_page1_heat if c.live_page1_heat is not None else -1,
                            c.heat_score,
                        ),
                        reverse=True,
                    )
                    for cand in expanded_candidates:
                        if state["global_stop"] or len(notes_by_id) >= total_count:
                            break
                        if cand.stop_reason in ("empty_page", "no_new_notes", "has_more_false", "budget_limit_reached", "api_error"):
                            continue
                        if per_kw_cap <= 1:
                            continue
                        kw_stop, kw_pages, kw_new, _ = _run_keyword_pages(
                            cand.keyword,
                            is_primary=False,
                            start_page=2,
                            end_page=per_kw_cap,
                            session_state=cand_sessions[cand.keyword],
                        )
                        cand.pages_fetched += kw_pages
                        cand.new_unique_notes += kw_new
                        cand.stop_reason = kw_stop
            else:
                # Standard zero-extra-probe mode: iterate strictly in descending seed-corpus heat order
                for cand in expanded_candidates:
                    if state["global_stop"] or len(notes_by_id) >= total_count:
                        break
                    kw_stop, kw_pages, kw_new, p1_heat = _run_keyword_pages(
                        cand.keyword,
                        is_primary=False,
                        start_page=1,
                        end_page=per_kw_cap,
                        session_state=cand_sessions[cand.keyword],
                    )
                    cand.pages_fetched += kw_pages
                    cand.new_unique_notes += kw_new
                    cand.live_page1_heat = p1_heat if kw_pages > 0 else None
                    cand.stop_reason = kw_stop

            if not state["global_stop"]:
                state["stop_reason"] = "expanded_keywords_exhausted"

    notes_in_order = [notes_by_id[nid] for nid in ordered_ids]
    ranked_notes = _rank_notes_for_sort(
        notes_in_order,
        sort=first_page_input["sort"],
        total_count=total_count,
    )

    result = SearchWorkflowResult(
        tag=primary_keyword,
        sort=first_page_input["sort"],
        total_count=total_count,
        page_size=page_size,
        note_type=note_type,
        note_time=note_time,
        note_range=note_range,
        max_pages=resolved_max_pages,
        pages_fetched=state["pages_fetched"],
        pages_from_checkpoint=state["pages_from_checkpoint"],
        stopped_at_page=state["stopped_at_page"],
        stop_reason=state["stop_reason"],
        raw_records_returned=state["raw_records_returned"],
        unique_notes_count=len(notes_by_id),
        returned_notes_count=len(ranked_notes),
        estimated_cost_usd=round(state["estimated_cost_usd"], 4),
        actual_cost_usd=round(state["actual_cost_usd"], 4),
        expand_keywords=expand_keywords,
        searched_keywords=searched_keywords,
        expanded_candidates=[asdict(c) for c in expanded_candidates],
        notes=ranked_notes,
        page_logs=page_logs,
        run_ids=run_ids,
        error=state["error"],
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
        result.output_json = str(json_path)

    if output_csv is not None:
        csv_path = Path(output_csv)
        write_notes_csv(ranked_notes, csv_path, utf8_bom=True)
        result.output_csv = str(csv_path)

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
    expand_keywords = bool(arguments.get("expand_keywords", False))
    max_expanded_keywords = int(arguments.get("max_expanded_keywords", 10))
    max_pages_per_keyword = arguments.get("max_pages_per_keyword")
    expansion_heat_probe = bool(arguments.get("expansion_heat_probe", False))
    extra_keywords = arguments.get("extra_keywords")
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
                expand_keywords=expand_keywords,
                max_expanded_keywords=max_expanded_keywords,
                max_pages_per_keyword=max_pages_per_keyword,
                expansion_heat_probe=expansion_heat_probe,
                extra_keywords=extra_keywords,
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
        expand_keywords=expand_keywords,
        max_expanded_keywords=max_expanded_keywords,
        max_pages_per_keyword=max_pages_per_keyword,
        expansion_heat_probe=expansion_heat_probe,
        extra_keywords=extra_keywords,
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
