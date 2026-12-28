"""Command-line interface for the EveryInfra Xiaohongshu Apify Actor."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .client import MissingTokenError, XhsApifyClient
from .enrich import EnrichProgress, enrich_notes_with_details, plan_enrich_notes
from .exporter import SUPPORTED_FORMATS, format_items, infer_format, write_output
from .workflow import (
    SEARCH_NOTES_TOOL_SCHEMA,
    PageProgress,
    plan_search_workflow,
    search_notes_workflow,
)
from .schema import (
    ACTION_SPECS,
    COMMENTS_SORTS,
    DEFAULT_ACTOR_ID,
    ESTIMATED_COST_USD,
    NOTE_NODE_TYPES,
    PRODUCT_REVIEW_SORTS,
    PRODUCT_SEARCH_SORTS,
    SEARCH_NOTE_RANGES,
    SEARCH_NOTE_TIMES,
    SEARCH_NOTE_TYPES,
    SEARCH_SORTS,
    TOPIC_SORTS,
    USER_SEARCH_TYPES,
    ValidationError,
    build_run_input,
)


def _build_common_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--token",
        default=None,
        help="Apify API Token（默认读取环境变量 APIFY_API_TOKEN 或 APIFY_TOKEN / .env）",
    )
    common.add_argument(
        "--actor-id",
        default=DEFAULT_ACTOR_ID,
        help=f"Apify Actor ID（默认: {DEFAULT_ACTOR_ID}）",
    )
    common.add_argument(
        "-f",
        "--format",
        choices=SUPPORTED_FORMATS,
        default=None,
        help="输出格式：summary / json / jsonl / csv（传 --output 时可按后缀自动推断）",
    )
    common.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="将结果写入指定文件路径（自动创建父目录）",
    )
    common.add_argument(
        "--bom",
        action="store_true",
        help="写文件时添加 UTF-8 BOM（方便 Windows Excel 直接打开中文 CSV）",
    )
    common.add_argument(
        "--max-pages",
        type=int,
        default=1,
        help="最多拉取的页数（默认 1 页，避免意外产生额外费用）",
    )
    common.add_argument(
        "--max-charge-usd",
        type=float,
        default=None,
        help="单次运行的 Apify 费用上限（USD），例如 0.05",
    )
    common.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="单次运行的超时时间（秒）",
    )
    common.add_argument(
        "--dry-run",
        action="store_true",
        help="仅校验参数并打印 run_input 与预估费用，不发起真实请求",
    )
    common.add_argument(
        "--mock",
        action="store_true",
        help="使用本地离线示例数据运行，不消耗 Apify 额度，也不需要 Token",
    )
    common.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="关闭 stderr 状态日志（适合管道处理）",
    )
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _build_common_parser()
    parser = argparse.ArgumentParser(
        prog="xhs-apify",
        description="小红书数据采集 CLI（基于 Apify blushing_parachute/everyinfra-xiaohongshu-api）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 0. actions (list all actions + pricing)
    subparsers.add_parser(
        "actions",
        help="列出所有 12 个支持的采集操作、必填参数与单次参考价格",
    )

    # 1. search
    p_search = subparsers.add_parser("search", parents=[common], help="按关键词搜索小红书笔记")
    p_search.add_argument("keyword", help="搜索关键词，例如 coffee")
    p_search.add_argument("--page", type=int, default=1, help="页码（从 1 开始，默认 1）")
    p_search.add_argument("--page-size", type=int, default=20, help="每页数量 1-100（默认 20）")
    p_search.add_argument("--sort", choices=SEARCH_SORTS, default="综合", help="排序方式")
    p_search.add_argument("--note-type", choices=SEARCH_NOTE_TYPES, default="不限", help="笔记类型")
    p_search.add_argument("--note-range", choices=SEARCH_NOTE_RANGES, default="不限", help="筛选范围")
    p_search.add_argument("--note-time", choices=SEARCH_NOTE_TIMES, default="不限", help="发布时间范围")
    p_search.add_argument("--search-id", default="", help="续页用的 search_id（可选）")
    p_search.add_argument("--session-id", default="", help="续页用的 session_id（可选）")

    # 2. note
    p_note = subparsers.add_parser("note", parents=[common], help="获取单条笔记详情")
    p_note.add_argument("note_id", help="24 位十六进制 note_id")
    p_note.add_argument(
        "--node-type",
        choices=NOTE_NODE_TYPES,
        default="images",
        help="节点类型（默认 images，官方建议优先用默认值）",
    )

    # 3. comments
    p_comments = subparsers.add_parser("comments", parents=[common], help="获取笔记一级评论")
    p_comments.add_argument("note_id", help="24 位十六进制 note_id")
    p_comments.add_argument("--num", type=int, default=15, help="每页评论数 1-100（默认 15）")
    p_comments.add_argument("--sort", choices=COMMENTS_SORTS, default="默认", help="评论排序")
    p_comments.add_argument("--cursor", default="", help="分页游标（来自上一页 next_cursor）")

    # 4. sub-comments
    p_sub = subparsers.add_parser("sub-comments", parents=[common], help="获取某条评论的二级回复")
    p_sub.add_argument("note_id", help="24 位十六进制 note_id")
    p_sub.add_argument("comment_id", help="24 位十六进制 comment_id")
    p_sub.add_argument("--num", type=int, default=10, help="每页回复数 1-100（默认 10）")
    p_sub.add_argument("--cursor", default="", help="分页游标")

    # 5. user-info
    p_uinfo = subparsers.add_parser("user-info", parents=[common], help="获取博主主页资料")
    p_uinfo.add_argument("user_id", help="24 位十六进制 user_id")

    # 6. user-post
    p_upost = subparsers.add_parser("user-post", parents=[common], help="获取博主发布的笔记")
    p_upost.add_argument("user_id", help="24 位十六进制 user_id")
    p_upost.add_argument("--cursor", default="", help="分页游标")

    # 7. user-followers
    p_ufol = subparsers.add_parser("user-followers", parents=[common], help="获取博主粉丝列表")
    p_ufol.add_argument("user_id", help="24 位十六进制 user_id")
    p_ufol.add_argument("--cursor", default="", help="分页游标")

    # 8. user-search
    p_usearch = subparsers.add_parser("user-search", parents=[common], help="按关键词搜索博主")
    p_usearch.add_argument("keyword", help="博主搜索关键词")
    p_usearch.add_argument("--page", type=int, default=1, help="页码（从 1 开始）")
    p_usearch.add_argument("--fans-count", default="all", help="粉丝数筛选（默认 all）")
    p_usearch.add_argument("--user-type", choices=USER_SEARCH_TYPES, default="all", help="用户类型")

    # 9. topic
    p_topic = subparsers.add_parser("topic", parents=[common], help="按话题 ID 获取笔记")
    p_topic.add_argument("topic_id", help="话题 ID")
    p_topic.add_argument("--sort", choices=TOPIC_SORTS, default="最新", help="排序方式")
    p_topic.add_argument("--last-note-ct", default="", help="翻页参数 last_note_ct")
    p_topic.add_argument("--last-note-id", default="", help="翻页参数 last_note_id（24 位十六进制）")
    p_topic.add_argument("--cursor-score", default="", help="翻页参数 cursor_score")

    # 10. product-search
    p_psearch = subparsers.add_parser("product-search", parents=[common], help="搜索小红书商品")
    p_psearch.add_argument("keyword", help="商品关键词")
    p_psearch.add_argument("--page", type=int, default=1, help="页码（从 1 开始）")
    p_psearch.add_argument("--sort", choices=PRODUCT_SEARCH_SORTS, default="综合", help="商品排序")
    p_psearch.add_argument(
        "--filter-tag",
        action="append",
        dest="filters_tags",
        default=[],
        help="商品筛选标签（可重复传入多个）",
    )

    # 11. product-detail
    p_pdetail = subparsers.add_parser("product-detail", parents=[common], help="获取商品详情")
    p_pdetail.add_argument("sku_id", help="商品 sku_id")

    # 12. product-review
    p_preview = subparsers.add_parser("product-review", parents=[common], help="获取商品评价")
    p_preview.add_argument("new_sku_id", help="商品 new_sku_id")
    p_preview.add_argument("--page", type=int, default=0, help="页码（从 0 开始，默认 0）")
    p_preview.add_argument(
        "--sort-strategy-type",
        choices=PRODUCT_REVIEW_SORTS,
        default="综合",
        help="评价排序",
    )

    # 13. raw JSON input
    p_raw = subparsers.add_parser(
        "raw",
        parents=[common],
        help="直接传入完整 JSON 参数执行任意支持的 action",
    )
    raw_src = p_raw.add_mutually_exclusive_group(required=True)
    raw_src.add_argument("--input-json", help='内联 JSON 字符串，例如 \'{"action":"search","keyword":"coffee"}\'')
    raw_src.add_argument("--input-file", type=Path, help="包含 run_input 的 JSON 文件路径")

    # 14. single-keyword search workflow (with total_count cap, dedupe, immediate empty-page stop)
    p_wf = subparsers.add_parser(
        "workflow",
        help="单标签/关键词分页采集工作流（支持 total_count 上限、去重、空页立刻停止与断点续传）",
    )
    p_wf.add_argument("tag", help="搜索标签或关键词，例如 北京胡同")
    p_wf.add_argument("--sort", choices=SEARCH_SORTS, default="最多点赞", help="排序方式（默认 最多点赞）")
    p_wf.add_argument("--total-count", type=int, default=10000, help="采集去重笔记总数上限（默认 10000）")
    p_wf.add_argument("--page-size", type=int, default=20, help="每页请求条数 1-100（默认 20）")
    p_wf.add_argument("--note-type", choices=SEARCH_NOTE_TYPES, default="不限", help="笔记类型过滤（默认 不限）")
    p_wf.add_argument("--note-range", choices=SEARCH_NOTE_RANGES, default="不限", help="笔记范围过滤")
    p_wf.add_argument("--note-time", choices=SEARCH_NOTE_TIMES, default="不限", help="发布时间范围过滤")
    p_wf.add_argument("--max-pages", type=int, default=None, help="可选：本次工作流总计硬性最大翻页上限")
    p_wf.add_argument("--max-budget-usd", type=float, default=None, help="可选：工作流最高预算（USD）")
    p_wf.add_argument(
        "--expand-keywords",
        action="store_true",
        help="开启关键词自动扩展开关：主词未凑够 total-count 时自动扩展词并按热度从高到低依次搜索直至凑够",
    )
    p_wf.add_argument(
        "--max-expanded-keywords",
        type=int,
        default=10,
        help="开启 --expand-keywords 时最多尝试的扩展词数量（默认 10）",
    )
    p_wf.add_argument(
        "--max-pages-per-keyword",
        type=int,
        default=None,
        help="开启 --expand-keywords 时每个词最多翻页数（默认 25）",
    )
    p_wf.add_argument(
        "--heat-probe",
        action="store_true",
        help="开启 --expand-keywords 时先抓各候选扩展词第 1 页测真实热度并保留数据，再按真实热度从高到低深翻",
    )
    p_wf.add_argument(
        "--extra-keyword",
        action="append",
        dest="extra_keywords",
        default=[],
        help="可选：手动追加的扩展关键词（可重复传入多个）",
    )
    p_wf.add_argument(
        "--max-duplicate-pages",
        type=int,
        default=1,
        help="单关键词连续多少页无新增去重笔记时立刻停止（默认 1）",
    )
    p_wf.add_argument(
        "--strict-match",
        action="store_true",
        help="仅保留标题或正文严格包含当前搜索词的笔记（默认保留小红书原生语义/近义词召回）",
    )
    p_wf.add_argument("--checkpoint-dir", type=Path, default=None, help="可选：每页落盘与断点续传目录")
    p_wf.add_argument("--output-json", type=Path, default=None, help="导出规范化 JSON 文件路径")
    p_wf.add_argument("--output-csv", type=Path, default=None, help="导出规范化 CSV 文件路径（自动带 UTF-8 BOM）")
    p_wf.add_argument("--token", default=None, help="Apify API Token（默认读取环境变量或 .env）")
    p_wf.add_argument("--actor-id", default=DEFAULT_ACTOR_ID, help=f"Apify Actor ID（默认: {DEFAULT_ACTOR_ID}）")
    p_wf.add_argument("--timeout", type=int, default=None, help="单页超时时间（秒）")
    p_wf.add_argument("--dry-run", action="store_true", help="仅校验参数并输出分页与预算计划，不发起真实请求")
    p_wf.add_argument("--mock", action="store_true", help="使用本地模拟数据运行（不消耗额度）")
    p_wf.add_argument("-q", "--quiet", action="store_true", help="关闭 stderr 进度日志")

    # 15. tool-schema (print OpenAI/MCP-compatible JSON Schema tool definition)
    subparsers.add_parser(
        "tool-schema",
        help="打印可供 Agent / Function Calling 直接使用的 Tool Call JSON Schema",
    )

    # 16. skill entrypoint: one keyword in, optional expansion, capped note pull
    p_skill = subparsers.add_parser(
        "skill",
        help="Skill 入口：给一个关键词，可选扩词，按上限采集并导出 CSV/JSON",
    )
    p_skill.add_argument("keyword", help="主搜索词，例如 北京胡同")
    p_skill.add_argument("--count", type=int, default=10, help="去重笔记上限（默认 10）")
    p_skill.add_argument("--sort", choices=SEARCH_SORTS, default="最多点赞", help="排序方式（默认 最多点赞）")
    p_skill.add_argument("--note-type", choices=SEARCH_NOTE_TYPES, default="不限", help="笔记类型（默认 不限）")
    p_skill.add_argument(
        "--expand",
        action="store_true",
        help="主词不够 --count 时，按热度扩展相关词继续挖",
    )
    p_skill.add_argument(
        "--extra-keyword",
        action="append",
        dest="extra_keywords",
        default=[],
        help="手动指定扩展词，可重复，例如 --extra-keyword 猫耳胡同 --extra-keyword 胡同美食",
    )
    p_skill.add_argument("--max-budget-usd", type=float, default=0.20, help="本次最高预算（默认 0.20 USD）")
    p_skill.add_argument("--output-dir", type=Path, default=Path("outputs"), help="导出目录（默认 outputs/）")
    p_skill.add_argument("--token", default=None, help="Apify API Token（默认读取环境变量或 .env）")
    p_skill.add_argument("--dry-run", action="store_true", help="只打印计划，不发起真实请求")
    p_skill.add_argument("--mock", action="store_true", help="使用本地模拟数据，不消耗额度")
    p_skill.add_argument("-q", "--quiet", action="store_true", help="关闭进度日志")

    # 17. enrich: backfill full note body (`desc`) & exact timestamps via `note` detail action
    p_enrich = subparsers.add_parser(
        "enrich",
        help="批量调用笔记详情接口补齐正文（desc）和精确发布时间（支持预算上限与断点续传）",
    )
    p_enrich.add_argument("input_file", type=Path, help="已导出的 JSON 或 CSV 文件路径")
    p_enrich.add_argument(
        "--limit",
        type=int,
        default=None,
        help="最多补抓多少条（设 0 可零费用仅从已有 JSON 的 raw 本地补齐作者/类型/图片并重导）",
    )
    p_enrich.add_argument(
        "--min-likes",
        type=int,
        default=None,
        help="仅对点赞数 >= N 的笔记补抓正文（用于控制成本）",
    )
    p_enrich.add_argument(
        "--max-budget-usd",
        type=float,
        default=1.0,
        help="本次补正文最高预算（USD，默认 1.0；单条参考价 $0.0073）",
    )
    p_enrich.add_argument(
        "--node-type",
        choices=NOTE_NODE_TYPES,
        default="images",
        help="详情接口节点类型（默认 images）",
    )
    p_enrich.add_argument(
        "--force",
        action="store_true",
        help="强制重抓已有正文的记录（默认跳过已有 desc 的记录）",
    )
    p_enrich.add_argument(
        "--checkpoint-dir",
        type=Path,
        default=None,
        help="断点目录（每条详情落盘保存，中断重跑不重复扣费）",
    )
    p_enrich.add_argument(
        "--output-csv",
        type=Path,
        default=None,
        help="导出补全后的 CSV 路径（默认 <输入文件名>_enriched.csv）",
    )
    p_enrich.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="导出补全后的 JSON 路径（默认 <输入文件名>_enriched.json）",
    )
    p_enrich.add_argument("--token", default=None, help="Apify API Token（默认读取环境变量或 .env）")
    p_enrich.add_argument("--actor-id", default=DEFAULT_ACTOR_ID, help=f"Apify Actor ID（默认: {DEFAULT_ACTOR_ID}）")
    p_enrich.add_argument("--timeout", type=int, default=None, help="单条请求超时时间（秒）")
    p_enrich.add_argument("--dry-run", action="store_true", help="只打印补抓计划与预估费用，不发起真实请求")
    p_enrich.add_argument("--mock", action="store_true", help="使用本地模拟数据运行，不消耗额度")
    p_enrich.add_argument("-q", "--quiet", action="store_true", help="关闭进度日志")

    return parser


def _extract_action_and_params(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    cmd = args.command
    if cmd == "raw":
        raw_text = (
            args.input_file.read_text(encoding="utf-8")
            if args.input_file is not None
            else args.input_json
        )
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"JSON 解析失败: {exc}") from exc
        if not isinstance(data, dict):
            raise ValidationError("raw 输入必须是 JSON 对象（dict）。")
        action = str(data.get("action") or "search")
        params = {k: v for k, v in data.items() if k != "action"}
        return action, params

    action = cmd.replace("-", "_")
    spec = ACTION_SPECS[action]
    params: dict[str, Any] = {}
    for key in (*spec.required, *spec.optional):
        if hasattr(args, key):
            val = getattr(args, key)
            if val is not None and val != "" and val != []:
                params[key] = val
    return action, params


def _print_actions_table() -> None:
    print("支持的 12 个小红书采集操作（EveryInfra Apify Actor）:\n")
    print(f"{'子命令':<16} {'Action':<16} {'单次参考价(USD)':<16} {'必填参数':<24} 说明")
    print("-" * 92)
    for name, spec in ACTION_SPECS.items():
        cmd = name.replace("_", "-")
        price = f"${ESTIMATED_COST_USD[name]:.4f}"
        req = ", ".join(spec.required)
        print(f"{cmd:<16} {name:<16} {price:<16} {req:<24} {spec.description}")
    print("\n提示: 每个 Apify 账号在 EveryInfra 系列 Actor 合计前 3 次请求免费，之后按次计费。")


def _skill_slug(keyword: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in keyword.strip())
    return cleaned.strip("_") or "keyword"


def _run_skill(args: argparse.Namespace) -> int:
    if args.count < 1:
        print("[参数错误] --count 必须 >= 1", file=sys.stderr)
        return 2

    extra_keywords = [kw.strip() for kw in (args.extra_keywords or []) if str(kw).strip()]
    expand = bool(args.expand or extra_keywords)
    slug = _skill_slug(args.keyword)
    output_csv = args.output_dir / f"{slug}_{args.count}.csv"
    output_json = args.output_dir / f"{slug}_{args.count}.json"

    try:
        if args.dry_run:
            plan = plan_search_workflow(
                tag=args.keyword,
                sort=args.sort,
                total_count=args.count,
                page_size=20,
                note_type=args.note_type,
                max_budget_usd=args.max_budget_usd,
                expand_keywords=expand,
                extra_keywords=extra_keywords,
            )
            plan["output_csv"] = str(output_csv)
            plan["output_json"] = str(output_json)
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0

        def _log_page(p: PageProgress) -> None:
            if not args.quiet:
                kw_label = f"[{p.keyword}] " if p.keyword else ""
                print(
                    f"[skill] {kw_label}第 {p.page} 页: 返回 {p.returned_count} 条 | "
                    f"新增 {p.new_unique_count} 条 | 累计 {p.cumulative_unique}/{args.count}",
                    file=sys.stderr,
                )

        result = search_notes_workflow(
            tag=args.keyword,
            sort=args.sort,
            total_count=args.count,
            page_size=20,
            note_type=args.note_type,
            max_budget_usd=args.max_budget_usd,
            expand_keywords=expand,
            extra_keywords=extra_keywords,
            output_json=output_json,
            output_csv=output_csv,
            token=args.token,
            mock=args.mock,
            on_page=_log_page,
        )
    except ValidationError as exc:
        print(f"[参数错误] {exc}", file=sys.stderr)
        return 2
    except MissingTokenError as exc:
        print(f"[缺少 Token] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[运行失败] {exc}", file=sys.stderr)
        return 1

    summary = result.to_summary_dict()
    summary["skill"] = "xhs-search"
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not result.error else 1


def _run_enrich(args: argparse.Namespace) -> int:
    input_path: Path = args.input_file
    output_csv = args.output_csv or input_path.with_name(f"{input_path.stem}_enriched.csv")
    output_json = args.output_json or input_path.with_name(f"{input_path.stem}_enriched.json")
    checkpoint_dir = args.checkpoint_dir or input_path.parent / "checkpoints" / f"{input_path.stem}_enrich"

    try:
        if args.dry_run:
            plan = plan_enrich_notes(
                input_path=input_path,
                node_type=args.node_type,
                limit=args.limit,
                min_likes=args.min_likes,
                max_budget_usd=args.max_budget_usd,
                force=args.force,
                checkpoint_dir=checkpoint_dir,
                output_csv=output_csv,
                output_json=output_json,
            )
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0

        def _log_progress(p: EnrichProgress) -> None:
            if not args.quiet:
                if p.error:
                    print(
                        f"[enrich] {p.index}/{p.total_targets} {p.note_id} 失败: {p.error}",
                        file=sys.stderr,
                    )
                else:
                    src = "checkpoint" if p.from_checkpoint else "live"
                    print(
                        f"[enrich] {p.index}/{p.total_targets} {p.note_id} ({src}): "
                        f"desc_len={p.desc_length} | 累计调用 {p.cumulative_live_calls} 次 | "
                        f"约 ${p.cumulative_cost_usd:.4f}",
                        file=sys.stderr,
                    )

        res = enrich_notes_with_details(
            input_path=input_path,
            node_type=args.node_type,
            limit=args.limit,
            min_likes=args.min_likes,
            max_budget_usd=args.max_budget_usd,
            force=args.force,
            checkpoint_dir=checkpoint_dir,
            output_csv=output_csv,
            output_json=output_json,
            token=args.token,
            actor_id=args.actor_id,
            mock=args.mock,
            timeout_secs=args.timeout,
            on_progress=_log_progress,
        )
    except ValidationError as exc:
        print(f"[参数错误] {exc}", file=sys.stderr)
        return 2
    except MissingTokenError as exc:
        print(f"[缺少 Token] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[运行失败] {exc}", file=sys.stderr)
        return 1

    print(json.dumps(res.to_summary_dict(), ensure_ascii=False, indent=2))
    return 0 if not res.error else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "actions":
        _print_actions_table()
        return 0

    if args.command == "tool-schema":
        print(json.dumps(SEARCH_NOTES_TOOL_SCHEMA, ensure_ascii=False, indent=2))
        return 0

    if args.command == "skill":
        return _run_skill(args)

    if args.command == "enrich":
        return _run_enrich(args)

    if args.command == "workflow":
        try:
            if args.dry_run:
                plan = plan_search_workflow(
                    tag=args.tag,
                    sort=args.sort,
                    total_count=args.total_count,
                    page_size=args.page_size,
                    note_type=args.note_type,
                    note_range=args.note_range,
                    note_time=args.note_time,
                    max_pages=args.max_pages,
                    max_budget_usd=args.max_budget_usd,
                    max_consecutive_duplicate_pages=args.max_duplicate_pages,
                    expand_keywords=args.expand_keywords,
                    max_expanded_keywords=args.max_expanded_keywords,
                    max_pages_per_keyword=args.max_pages_per_keyword,
                    expansion_heat_probe=args.heat_probe,
                    extra_keywords=args.extra_keywords,
                    actor_id=args.actor_id,
                )
                print(json.dumps(plan, ensure_ascii=False, indent=2))
                return 0

            def _log_page(p: PageProgress) -> None:
                if not args.quiet:
                    src = "checkpoint" if p.from_checkpoint else "live"
                    kw_label = f"[{p.keyword}] " if p.keyword else ""
                    print(
                        f"[workflow] {kw_label}第 {p.page} 页 ({src}): 返回 {p.returned_count} 条 | "
                        f"新增 {p.new_unique_count} 条 | 累计去重 {p.cumulative_unique}/{args.total_count}",
                        file=sys.stderr,
                    )

            wf_res = search_notes_workflow(
                tag=args.tag,
                sort=args.sort,
                total_count=args.total_count,
                page_size=args.page_size,
                note_type=args.note_type,
                note_range=args.note_range,
                note_time=args.note_time,
                max_pages=args.max_pages,
                max_budget_usd=args.max_budget_usd,
                max_consecutive_duplicate_pages=args.max_duplicate_pages,
                strict_match=args.strict_match,
                expand_keywords=args.expand_keywords,
                max_expanded_keywords=args.max_expanded_keywords,
                max_pages_per_keyword=args.max_pages_per_keyword,
                expansion_heat_probe=args.heat_probe,
                extra_keywords=args.extra_keywords,
                checkpoint_dir=args.checkpoint_dir,
                output_json=args.output_json,
                output_csv=args.output_csv,
                token=args.token,
                actor_id=args.actor_id,
                mock=args.mock,
                timeout_secs=args.timeout,
                on_page=_log_page,
            )
        except ValidationError as exc:
            print(f"[参数错误] {exc}", file=sys.stderr)
            return 2
        except MissingTokenError as exc:
            print(f"[缺少 Token] {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"[运行失败] {exc}", file=sys.stderr)
            return 1

        print(json.dumps(wf_res.to_summary_dict(), ensure_ascii=False, indent=2))
        return 0

    try:
        action, params = _extract_action_and_params(args)
        run_input = build_run_input(action, params)
    except ValidationError as exc:
        print(f"[参数错误] {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"[文件错误] {exc}", file=sys.stderr)
        return 2

    if args.max_pages < 1:
        print("[参数错误] --max-pages 必须 >= 1", file=sys.stderr)
        return 2

    unit_cost = ESTIMATED_COST_USD.get(action, 0.0)
    est_total = unit_cost * args.max_pages

    if args.dry_run:
        preview = {
            "actor_id": args.actor_id,
            "run_input": run_input,
            "max_pages": args.max_pages,
            "estimated_max_cost_usd": round(est_total, 4),
        }
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return 0

    try:
        client = XhsApifyClient(
            token=args.token,
            actor_id=args.actor_id,
            mock=args.mock,
        )
        results = client.run_paginated(
            action,
            params,
            max_pages=args.max_pages,
            max_total_charge_usd=args.max_charge_usd,
            timeout_secs=args.timeout,
        )
    except MissingTokenError as exc:
        print(f"[缺少 Token] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[运行失败] {exc}", file=sys.stderr)
        return 1

    all_items: list[dict[str, Any]] = []
    for res in results:
        all_items.extend(res.items)

    fmt = infer_format(args.output, args.format)
    rendered = format_items(all_items, fmt)
    write_output(rendered, args.output, utf8_bom=args.bom)

    if not args.quiet:
        mode_tag = "[MOCK]" if args.mock else "[LIVE]"
        print(
            f"{mode_tag} 完成 {action}：共 {len(results)} 页，获取 {len(all_items)} 条记录。",
            file=sys.stderr,
        )
        for idx, res in enumerate(results, start=1):
            if res.dataset_url:
                print(f"  第 {idx} 页数据集: {res.dataset_url}", file=sys.stderr)
        last_pag = results[-1].pagination if results else {}
        if last_pag.get("next_cursor"):
            print(
                f"  下一页 cursor: {last_pag['next_cursor']}",
                file=sys.stderr,
            )
        if args.output is not None:
            print(f"  已写入文件: {args.output} ({fmt})", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
