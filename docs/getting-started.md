# 小红书采集：从拉代码到跑 Skill

按下面顺序做即可。全程在仓库根目录操作。

## 1. 拉取代码

本机需要已安装 Git。直接使用 HTTPS 地址克隆，不需要配置 SSH 密钥：

```bash
git clone https://github.com/iis-MarkKuang/webpilot.git
cd webpilot
```

以后更新代码：

```bash
git pull
```

## 2. 配置 Python 环境

需要 Python 3.10 或更高版本。

macOS / Linux：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

看到命令行前面出现 `(.venv)` 就说明环境已启用。关掉终端后，下次要重新执行 `source .venv/bin/activate`。

确认命令可用：

```bash
xhs-apify skill --help
```

如果提示找不到 `xhs-apify`，改用：

```bash
python -m xhs_apify skill --help
```

## 3. 配置 Apify API Key

1. 打开 [Apify Console](https://console.apify.com)，登录。
2. 进入 **Settings → API & Integrations**，或直接打开 [API 设置页](https://console.apify.com/settings/integrations)。
3. 在 **Personal API tokens** 里复制 Token。正常 Token 以 `apify_api_` 开头。
4. 在仓库根目录创建本地配置文件：

```bash
cp .env.example .env
```

5. 编辑 `.env`，写成下面这样，把后半段换成你自己的 Token：

```bash
APIFY_API_TOKEN=apify_api_你的token
```

注意：

- `.env` 已被 Git 忽略，不要提交，也不要发到聊天里。
- 不要把 Token 写进命令行参数。
- 如果在 Cursor Cloud Agent 里跑，把 `APIFY_API_TOKEN` 配到 Cloud Agents 的 Secrets 里。新加的 Secret 只会出现在之后新启动的环境中。

先不花钱检查命令是否通：

```bash
xhs-apify skill "北京胡同" --count 10 --dry-run
xhs-apify skill "北京胡同" --count 10 --mock
```

`--dry-run` 只打印计划。`--mock` 用本地假数据，每页只有 3 条，凑不满 10 条是正常的。

## 4. 调用 Skill

真实采集会消耗 Apify 额度。搜索大约每页 `$0.0321`。上游每页大约返回 20 条，所以先拉 10 条通常只请求 1 页。

只搜一个关键词，默认按点赞从高到低：

```bash
xhs-apify skill "北京胡同" --count 10
```

主词不够时自动扩词，并指定扩展词。只要写了 `--extra-keyword`，就会打开扩词：

```bash
xhs-apify skill "北京胡同" --count 10 --expand \
  --extra-keyword "猫耳胡同" \
  --extra-keyword "胡同美食"
```

常用可选参数：

| 目的 | 参数 |
|---|---|
| 拉 N 条 | `--count N` |
| 按最新排序 | `--sort 最新` |
| 只要图文 | `--note-type 普通笔记` |
| 限制花费 | `--max-budget-usd 0.20` |

如果是让 Agent 来跑，直接说关键词和条数即可，例如：「用 xhs-search skill 拉 10 条北京胡同，并扩到猫耳胡同、胡同美食」。Agent 会按 `.cursor/skills/xhs-search/SKILL.md` 调用上面的命令。

## 5. 查看结果

命令结束后会生成：

- `outputs/北京胡同_10.csv`
- `outputs/北京胡同_10.json`

CSV 可用 Excel 打开。里面有标题、正文、作者、点赞、笔记链接、实际搜索词和图片链接。

终端还会打印一段 JSON 摘要，重点看：

- `returned_notes_count`：实际返回条数
- `searched_keywords`：实际搜过的词
- `stop_reason`：为什么停止
- `actual_cost_usd`：本次花费
- `output_csv`：结果文件路径

## 6. 补齐笔记正文（`desc`）

EveryInfra 上游 `search` 接口改版后不再返回正文（`desc`）。如果分析需要完整正文，可以用 `xhs-apify enrich` 对已导出的 JSON 或 CSV 批量调 `note` 详情接口补齐正文和精确到秒的 `posted_at`（单条约 `$0.0073`，默认写到 `*_enriched.csv` / `*_enriched.json`，不覆盖原文件，并自动落盘断点支持中断续跑）：

```bash
# 1. 先预估费用（不扣费）
xhs-apify enrich outputs/北京胡同_10.json --limit 10 --max-budget-usd 0.10 --dry-run

# 2. 按筛选条件与预算上限补齐正文（例如只补点赞 >= 100 的笔记）
xhs-apify enrich outputs/北京胡同_10.json --min-likes 100 --max-budget-usd 1.00
```

如果手里已有之前抓过的 JSON，只想零费用本地补齐新接口的 `author_nickname`、`note_type`、`posted_at` 和全部图片链接：

```bash
xhs-apify enrich outputs/旧文件.json --limit 0
```

## 7. 常见问题

**提示缺少 Token**  
确认已经 `source .venv/bin/activate`，并且 `.env` 里的 `APIFY_API_TOKEN` 不是空的。

**`Monthly usage hard limit exceeded`**  
Apify 账号本月用量到上限了。到 Apify 控制台提高上限，或等下个计费周期后再跑。

**克隆时报 `Authentication failed`**  
通常是本机凭据管理器 / 钥匙串里缓存了过期的 GitHub 密码或 Token。可以先跳过本地缓存凭证拉取：

```bash
git -c credential.helper= clone https://github.com/iis-MarkKuang/webpilot.git
```

如果仍不行，再清理系统凭据管理器 / 钥匙串中旧的 `github.com` 条目。

**扩词没有执行**  
主词已经凑够 `--count` 时，不会继续搜扩展词。这是为了避免多余扣费。
