---
name: xhs-search
description: 用小红书采集 CLI 按关键词挖笔记。用户给出关键词（如北京胡同），并可要求扩词（如猫耳胡同、胡同美食）、指定条数、排序或图文类型时使用。
---

# 小红书关键词采集

用户只要丢来一个关键词，就用仓库里的 `xhs-apify skill` 采集。不要自己拼 Apify 请求，也不要打印 `APIFY_API_TOKEN`。

环境还没配好时，先按 `docs/getting-started.md` 拉代码、建虚拟环境、写入 `.env`。

## 什么时候用

- 用户说搜索、采集、挖数据，并给出小红书关键词，例如「北京胡同」
- 用户要求扩词、换词或追加相关词，例如「扩成猫耳胡同」「再加上胡同美食」
- 用户指定条数，例如「先拉 10 条」

## 怎么调用

在仓库根目录执行。Token 从环境变量 `APIFY_API_TOKEN` 读取。

只搜主词，默认最多 10 条、按点赞倒序：

```bash
xhs-apify skill "北京胡同" --count 10
```

主词不够时自动扩词，并强制带上用户点名的扩展词：

```bash
xhs-apify skill "北京胡同" --count 10 --expand \
  --extra-keyword "猫耳胡同" \
  --extra-keyword "胡同美食"
```

先看计划、不扣费：

```bash
xhs-apify skill "北京胡同" --count 10 --expand --extra-keyword "猫耳胡同" --dry-run
```

离线检查命令是否通。模拟数据每页只有 3 条，凑不满 10 条是正常的：

```bash
xhs-apify skill "北京胡同" --count 10 --mock
```

## 参数怎么对应

| 用户说法 | 参数 |
|---|---|
| 关键词 / 标签 | 位置参数 `keyword` |
| 拉 N 条 | `--count N` |
| 要扩词 | `--expand` |
| 扩成某个具体词 | `--extra-keyword`，可重复；传入后会自动打开扩词 |
| 按点赞 / 最新 | `--sort 最多点赞` 或 `--sort 最新` |
| 只要图文 | `--note-type 普通笔记` |

上游搜索每页大约 20 条。`--count 10` 通常只请求 1 页，然后截成 10 条。主词已经凑够 `--count` 时，即使开了扩词也不会继续搜扩展词。

## 结果

命令会写出：

- `outputs/<关键词>_<条数>.csv`
- `outputs/<关键词>_<条数>.json`

并向 stdout 打印 JSON 摘要，至少核对：

- `returned_notes_count` 是否达到要求，或说明为什么提前停止
- `searched_keywords` 实际搜了哪些词
- `output_csv` / `output_json` 路径
- `actual_cost_usd`

回复用户时给出条数、实际搜索词、文件路径，以及前几条的标题、作者、点赞和链接。不要输出 Token。

## 失败时

- 提示缺少 Token：说明当前环境没有 `APIFY_API_TOKEN`，不要改用别的密钥，也不要把 Token 写进命令行或回复。
- `--dry-run` 和 `--mock` 不消耗额度。真实采集前，如果用户没说条数，先按 10 条跑，并说明这是小规模试拉。
