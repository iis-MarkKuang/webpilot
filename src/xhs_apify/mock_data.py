"""Offline mock responses for `--mock` testing without consuming Apify quota."""

from __future__ import annotations

import hashlib
from typing import Any


def generate_mock_result(run_input: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return (dataset_items, pagination_info) resembling EveryInfra Actor output."""
    action = run_input.get("action", "search")

    if action == "search":
        keyword = str(run_input.get("keyword", "coffee"))
        kw_hex = hashlib.sha1(keyword.encode("utf-8")).hexdigest()[:4]
        page = int(run_input.get("page", 1))
        page_size = min(int(run_input.get("page_size", 20)), 3)
        items = [
            {
                "action": "search",
                "record_id": f"6750a1b2c3d4e5f6{kw_hex}{page:02d}{idx:02d}",
                "data": {
                    "id": f"6750a1b2c3d4e5f6{kw_hex}{page:02d}{idx:02d}",
                    "title": f"[Mock P{page}] {keyword} 探店测评 #{idx}",
                    "type": "normal" if idx % 2 else "video",
                    "user": {
                        "user_id": f"5f12a3b4c5d6e7f8000000{idx:02d}",
                        "nickname": f"小红书达人_{idx}",
                    },
                    "interact_info": {
                        "liked_count": str(120 * page + idx * 37),
                        "collected_count": str(45 * page + idx * 12),
                        "comment_count": str(18 * page + idx * 5),
                    },
                    "note_url": f"https://www.xiaohongshu.com/explore/6750a1b2c3d4e5f6{kw_hex}{page:02d}{idx:02d}",
                },
            }
            for idx in range(1, page_size + 1)
        ]
        return items, {"page": page, "has_more": page < 3}

    if action == "note":
        note_id = run_input["note_id"]
        items = [
            {
                "action": "note",
                "record_id": note_id,
                "data": {
                    "note_id": note_id,
                    "title": "[Mock] 手冲咖啡入门完整指南",
                    "desc": "分享研磨度、水温与闷蒸时间的实测对比。",
                    "type": run_input.get("node_type", "images"),
                    "user": {
                        "user_id": "5f12a3b4c5d6e7f800000001",
                        "nickname": "咖啡实验室",
                    },
                    "interact_info": {
                        "liked_count": "1280",
                        "collected_count": "642",
                        "comment_count": "95",
                    },
                    "tag_list": ["手冲咖啡", "咖啡推荐"],
                },
            }
        ]
        return items, {"has_more": False}

    if action in ("comments", "sub_comments"):
        note_id = run_input["note_id"]
        cursor = run_input.get("cursor", "")
        page_num = 1 if not cursor else int(cursor.replace("mock_cursor_", "") or "1")
        next_cursor = f"mock_cursor_{page_num + 1}" if page_num < 3 else ""
        items = [
            {
                "action": action,
                "record_id": f"6760c1d2e3f4a5b60000{page_num:02d}{idx:02d}",
                "data": {
                    "id": f"6760c1d2e3f4a5b60000{page_num:02d}{idx:02d}",
                    "note_id": note_id,
                    "content": f"[Mock P{page_num}] 这篇分享很实用 #{idx}",
                    "like_count": str(10 + idx * 4),
                    "user_info": {
                        "user_id": f"5e11a2b3c4d5e6f7000000{idx:02d}",
                        "nickname": f"评论用户_{idx}",
                    },
                },
            }
            for idx in range(1, 3)
        ]
        return items, {"next_cursor": next_cursor, "has_more": bool(next_cursor)}

    if action == "user_info":
        user_id = run_input["user_id"]
        items = [
            {
                "action": "user_info",
                "record_id": user_id,
                "data": {
                    "user_id": user_id,
                    "nickname": "[Mock] 咖啡生活方式博主",
                    "desc": "每日更新精品咖啡与探店攻略",
                    "fans": "28400",
                    "follows": "156",
                    "interaction": "195000",
                },
            }
        ]
        return items, {"has_more": False}

    if action in ("user_post", "user_followers"):
        user_id = run_input["user_id"]
        cursor = run_input.get("cursor", "")
        page_num = 1 if not cursor else int(cursor.replace("mock_cursor_", "") or "1")
        next_cursor = f"mock_cursor_{page_num + 1}" if page_num < 3 else ""
        if action == "user_post":
            items = [
                {
                    "action": "user_post",
                    "record_id": f"6770a1b2c3d4e5f60000{page_num:02d}{idx:02d}",
                    "data": {
                        "id": f"6770a1b2c3d4e5f60000{page_num:02d}{idx:02d}",
                        "title": f"[Mock P{page_num}] 博主精选笔记 #{idx}",
                        "user_id": user_id,
                        "liked_count": str(200 + idx * 33),
                    },
                }
                for idx in range(1, 3)
            ]
        else:
            items = [
                {
                    "action": "user_followers",
                    "record_id": f"5d11a2b3c4d5e6f70000{page_num:02d}{idx:02d}",
                    "data": {
                        "user_id": f"5d11a2b3c4d5e6f70000{page_num:02d}{idx:02d}",
                        "nickname": f"[Mock P{page_num}] 粉丝用户_{idx}",
                        "fans": str(50 + idx * 11),
                    },
                }
                for idx in range(1, 3)
            ]
        return items, {"next_cursor": next_cursor, "has_more": bool(next_cursor)}

    if action == "user_search":
        keyword = run_input.get("keyword", "coffee")
        page = int(run_input.get("page", 1))
        items = [
            {
                "action": "user_search",
                "record_id": f"5c11a2b3c4d5e6f70000{page:02d}{idx:02d}",
                "data": {
                    "user_id": f"5c11a2b3c4d5e6f70000{page:02d}{idx:02d}",
                    "nickname": f"[Mock P{page}] {keyword}博主_{idx}",
                    "fans": str(1000 * idx),
                    "red_id": f"xhs_{page}_{idx}",
                },
            }
            for idx in range(1, 3)
        ]
        return items, {"page": page, "has_more": page < 3}

    if action == "topic":
        topic_id = run_input["topic_id"]
        items = [
            {
                "action": "topic",
                "record_id": f"6780a1b2c3d4e5f60000010{idx}",
                "data": {
                    "id": f"6780a1b2c3d4e5f60000010{idx}",
                    "topic_id": topic_id,
                    "title": f"[Mock] 话题 {topic_id} 热门笔记 #{idx}",
                    "liked_count": str(300 + idx * 50),
                },
            }
            for idx in range(1, 3)
        ]
        return items, {"has_more": False}

    if action == "product_search":
        keyword = run_input.get("keyword", "coffee")
        page = int(run_input.get("page", 1))
        items = [
            {
                "action": "product_search",
                "record_id": f"sku_{page}_{idx}",
                "data": {
                    "sku_id": f"sku_{page}_{idx}",
                    "title": f"[Mock P{page}] {keyword} 精品豆 250g #{idx}",
                    "price": 68 + idx * 10,
                    "sales": f"{120 * idx}+",
                },
            }
            for idx in range(1, 3)
        ]
        return items, {"page": page, "has_more": page < 3}

    if action == "product_detail":
        sku_id = run_input["sku_id"]
        items = [
            {
                "action": "product_detail",
                "record_id": sku_id,
                "data": {
                    "sku_id": sku_id,
                    "title": f"[Mock] 商品详情 {sku_id}",
                    "price": 89,
                    "shop_name": "模拟咖啡旗舰店",
                },
            }
        ]
        return items, {"has_more": False}

    if action == "product_review":
        new_sku_id = run_input["new_sku_id"]
        page = int(run_input.get("page", 0))
        items = [
            {
                "action": "product_review",
                "record_id": f"rev_{page}_{idx}",
                "data": {
                    "new_sku_id": new_sku_id,
                    "review_id": f"rev_{page}_{idx}",
                    "content": f"[Mock P{page}] 口感醇厚，发货很快 #{idx}",
                    "score": 5,
                },
            }
            for idx in range(1, 3)
        ]
        return items, {"page": page, "has_more": page < 2}

    return [], {"has_more": False}
