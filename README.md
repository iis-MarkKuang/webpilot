# 小红书 Apify Python 采集工具 (`xhs-apify`)

基于 Apify Actor `blushing_parachute/everyinfra-xiaohongshu-api` 封装的可复用 Python 命令行工具与 SDK，完整覆盖其 12 项免 Cookie 小红书数据采集能力，内置参数本地校验、费用预览（`--dry-run`）、离线模拟模式（`--mock`）、手动分页控制与 JSON / JSONL / CSV 导出。

## 功能特点

- **覆盖全部 12 个操作**：`search`、`note`、`comments`、`sub-comments`、`user-info`、`user-post`、`user-followers`、`user-search`、`topic`、`product-search`、`product-detail`、`product-review`，另支持 `raw` 直接传入 JSON。
- **防误扣费设计**：
  - 默认只拉取 **1 页**（需显式传入 `--max-pages N` 才会翻页）。
  - 发起请求前在本地校验必填字段、枚举值和 24 位十六进制 ID，避免无效参数浪费免费试用次数。
  - 支持 `--dry-run` 预览完整 `run_input` 与预估费用，`--max-charge-usd` 设置单次运行费用上限。
- **多格式导出**：终端摘要（`summary`）、`json`、`jsonl`、`csv`（支持嵌套字段自动展平与 `--bom` 兼容 Windows Excel 中文）。
- **离线验证**：`--mock` 模式无需 Token、不消耗 Apify 额度，即可验证命令参数和下游导出流程。

## 安装

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

安装完成后即可直接使用 `xhs-apify` 命令（或通过 `python -m xhs_apify` 运行）。

## 配置 Apify API Token

工具按以下顺序读取 Token：`--token` 参数 > 环境变量 `APIFY_API_TOKEN` > 环境变量 `APIFY_TOKEN` > 本地 `.env` 文件。

- **在 Cursor Cloud Agents 中**：请在 Cursor Dashboard 的 **Cloud Agents > Secrets** 中新增 `APIFY_API_TOKEN`。
- **在本地电脑中**：复制 `.env.example` 为 `.env` 并填入你的 Token（`.env` 已被 `.gitignore` 忽略，请勿提交到仓库）：

```bash
cp .env.example .env
# 编辑 .env，设置 APIFY_API_TOKEN=apify_api_...
```

## 快速上手

### 1. 查看所有支持的采集操作与单次参考价格

```bash
xhs-apify actions
```

### 2. 先用 `--dry-run` 或 `--mock` 验证命令（不花钱、不需要 Token）

```bash
# 校验参数并查看将发送到 Apify 的 JSON 与预估费用
xhs-apify search coffee --sort 最多点赞 --dry-run

# 使用本地示例数据跑通 CSV 导出
xhs-apify search coffee --mock --max-pages 2 -o outputs/coffee.csv --bom
```

### 3. 真实采集常用示例

```bash
# 关键词搜索笔记（终端摘要）
xhs-apify search coffee --sort 综合 --note-time 一个月内

# 搜索并导出为 JSON / CSV（带 UTF-8 BOM 方便 Excel 打开）
xhs-apify search "手冲咖啡" -o outputs/coffee.json
xhs-apify search "手冲咖啡" --max-pages 2 --max-charge-usd 0.08 -o outputs/coffee.csv --bom

# 获取单条笔记详情（note_id 须为 24 位十六进制）
xhs-apify note 6750a1b2c3d4e5f600000101 -f json

# 获取笔记评论（自动按 next_cursor 翻页最多 2 页）
xhs-apify comments 6750a1b2c3d4e5f600000101 --sort 最多点赞 --max-pages 2 -o outputs/comments.jsonl

# 获取二级评论回复
xhs-apify sub-comments 6750a1b2c3d4e5f600000101 6760c1d2e3f4a5b600000101

# 博主资料 / 博主笔记 / 搜博主
xhs-apify user-info 5f12a3b4c5d6e7f800000001
xhs-apify user-post 5f12a3b4c5d6e7f800000001 --max-pages 2 -o outputs/posts.csv
xhs-apify user-search "咖啡师" --user-type regular_user

# 话题与商品
xhs-apify topic 5c1234567890 --sort 最热
xhs-apify product-search "挂耳咖啡" --sort 销量 -o outputs/products.csv
xhs-apify product-detail sku_123456
xhs-apify product-review new_sku_123456 --page 0

# 直接使用原始 JSON 文件或字符串
xhs-apify raw --input-json '{"action":"search","keyword":"coffee","page_size":20}' -f json
```

## 在 Python 代码中复用

```python
from xhs_apify import XhsApifyClient

# 自动从 APIFY_API_TOKEN 环境变量或 .env 读取 Token
client = XhsApifyClient()

# 单页搜索
res = client.search("coffee", sort="最多点赞", page=1)
print("Dataset:", res.dataset_url)
for item in res.items:
    print(item)

# 多页拉取评论（自动追踪 next_cursor）
pages = client.run_paginated("comments", {"note_id": "6750a1b2c3d4e5f600000101"}, max_pages=2)
all_comments = [item for page in pages for item in page.items]
```

## 运行测试

```bash
pytest
```
