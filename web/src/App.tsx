import { useEffect, useMemo, useState } from 'react'
import {
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  FileJson,
  FileSpreadsheet,
  Filter,
  Loader2,
  Search,
} from 'lucide-react'
import { exportNotesCsv, parseNotesCsv, type NoteRecord } from './lib/csv'

type SortKey = 'likes_desc' | 'collects_desc' | 'comments_desc' | 'rank_asc'

interface DownloadAsset {
  title: string
  filename: string
  href: string
  sizeLabel: string
  badge: string
  description: string
  kind: 'csv' | 'json'
  primary?: boolean
}

const DOWNLOAD_ASSETS: DownloadAsset[] = [
  {
    title: '全量 7,110 条去重笔记 CSV',
    filename: 'beijing_hutong_10k.csv',
    href: '/downloads/beijing_hutong_10k.csv',
    sizeLabel: '3.1 MB',
    badge: '主交付 · 推荐下载',
    description: 'UTF-8 BOM 编码，Excel 打开不乱码；含 search_keyword、点赞/收藏/评论、作者与原帖链接。',
    kind: 'csv',
    primary: true,
  },
  {
    title: '全量采集运行报告 JSON',
    filename: 'beijing_hutong_10k_report.json',
    href: '/downloads/beijing_hutong_10k_report.json',
    sizeLabel: '35 KB',
    badge: '统计元数据',
    description: '47 个搜索词、67 个子任务命中明细、分页页数、费用汇总与停机原因。',
    kind: 'json',
  },
  {
    title: '单关键词 Top 200 CSV',
    filename: 'beijing_hutong_top200.csv',
    href: '/downloads/beijing_hutong_top200.csv',
    sizeLabel: '89 KB',
    badge: '首批样本',
    description: '仅搜索「北京胡同」按最多点赞排序的前 200 条普通笔记。',
    kind: 'csv',
  },
  {
    title: '单关键词 Top 200 JSON',
    filename: 'beijing_hutong_top200.json',
    href: '/downloads/beijing_hutong_top200.json',
    sizeLabel: '2.1 MB',
    badge: '含原始结构',
    description: '首批 Top 200 笔记的完整 JSON 记录与原始字段。',
    kind: 'json',
  },
]

const PAGE_SIZE = 50

function formatNumber(n: number): string {
  return n.toLocaleString('en-US')
}

export default function App() {
  const [notes, setNotes] = useState<NoteRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [query, setQuery] = useState('')
  const [selectedKeyword, setSelectedKeyword] = useState('ALL')
  const [minLikes, setMinLikes] = useState(0)
  const [sortBy, setSortBy] = useState<SortKey>('likes_desc')
  const [page, setPage] = useState(1)

  useEffect(() => {
    let cancelled = false

    async function loadDataset() {
      try {
        setLoading(true)
        setError(null)
        const resp = await fetch('/downloads/beijing_hutong_10k.csv')
        if (!resp.ok) {
          throw new Error(`加载数据集失败 (HTTP ${resp.status})`)
        }
        const text = await resp.text()
        if (!cancelled) {
          setNotes(parseNotesCsv(text))
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载 CSV 时发生未知错误')
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void loadDataset()
    return () => {
      cancelled = true
    }
  }, [])

  const keywordCounts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const note of notes) {
      counts.set(note.searchKeyword, (counts.get(note.searchKeyword) ?? 0) + 1)
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1])
  }, [notes])

  const filteredNotes = useMemo(() => {
    const q = query.trim().toLowerCase()
    const matched = notes.filter((n) => {
      if (selectedKeyword !== 'ALL' && n.searchKeyword !== selectedKeyword) return false
      if (minLikes > 0 && n.likedCount < minLikes) return false
      if (!q) return true
      return (
        n.title.toLowerCase().includes(q) ||
        n.authorNickname.toLowerCase().includes(q) ||
        n.searchKeyword.toLowerCase().includes(q) ||
        n.noteId.toLowerCase().includes(q)
      )
    })

    const sorted = [...matched]
    sorted.sort((a, b) => {
      if (sortBy === 'likes_desc') return b.likedCount - a.likedCount || a.rank - b.rank
      if (sortBy === 'collects_desc') return b.collectedCount - a.collectedCount || b.likedCount - a.likedCount
      if (sortBy === 'comments_desc') return b.commentCount - a.commentCount || b.likedCount - a.likedCount
      return a.rank - b.rank
    })
    return sorted
  }, [notes, query, selectedKeyword, minLikes, sortBy])

  const totalPages = Math.max(1, Math.ceil(filteredNotes.length / PAGE_SIZE))
  const safePage = Math.min(page, totalPages)
  const pageRows = useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE
    return filteredNotes.slice(start, start + PAGE_SIZE)
  }, [filteredNotes, safePage])

  const stats = useMemo(() => {
    if (notes.length === 0) {
      return { total: 7110, keywords: 47, maxLikes: 82416, medianLikes: 27 }
    }
    const likes = notes.map((n) => n.likedCount).sort((a, b) => a - b)
    const mid = Math.floor(likes.length / 2)
    const medianLikes =
      likes.length % 2 === 0 ? Math.round((likes[mid - 1] + likes[mid]) / 2) : likes[mid]
    return {
      total: notes.length,
      keywords: keywordCounts.length,
      maxLikes: likes[likes.length - 1] ?? 0,
      medianLikes,
    }
  }, [notes, keywordCounts])

  const handleFilterChange = <T,>(setter: (val: T) => void, val: T) => {
    setter(val)
    setPage(1)
  }

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900">
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-col gap-4 px-4 py-6 sm:flex-row sm:items-end sm:justify-between sm:px-6">
          <div className="space-y-1.5">
            <p className="text-xs font-medium tracking-wider text-stone-500 uppercase">
              小红书采集交付 · 普通笔记（图文）
            </p>
            <h1 className="text-2xl font-semibold tracking-tight text-stone-950 sm:text-3xl">
              北京胡同 · 7,110 条笔记数据下载与检索
            </h1>
            <p className="text-sm text-stone-600">
              覆盖 47 个热度扩展关键词 · 已按 Note ID 全局去重并保留来源搜索词
            </p>
          </div>
          <a
            href="/downloads/beijing_hutong_10k.csv"
            download="beijing_hutong_10k.csv"
            className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-stone-900 px-5 py-3 text-sm font-medium text-white transition hover:bg-stone-800"
          >
            <Download className="h-4 w-4" />
            一键下载全量 CSV (3.1 MB)
          </a>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-8 px-4 py-8 sm:px-6">
        <section aria-label="下载文件列表" className="space-y-3">
          <h2 className="text-sm font-semibold tracking-wide text-stone-700 uppercase">
            可直接下载的数据文件
          </h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {DOWNLOAD_ASSETS.map((asset) => {
              const Icon = asset.kind === 'csv' ? FileSpreadsheet : FileJson
              return (
                <div
                  key={asset.filename}
                  className={`flex flex-col justify-between rounded-xl border p-4 ${
                    asset.primary
                      ? 'border-stone-900 bg-white ring-1 ring-stone-900/10'
                      : 'border-stone-200 bg-white'
                  }`}
                >
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium ${
                          asset.primary
                            ? 'bg-stone-900 text-white'
                            : 'bg-stone-100 text-stone-700'
                        }`}
                      >
                        <Icon className="h-3.5 w-3.5" />
                        {asset.badge}
                      </span>
                      <span className="font-mono text-xs text-stone-500">{asset.sizeLabel}</span>
                    </div>
                    <div>
                      <h3 className="text-sm font-semibold text-stone-900">{asset.title}</h3>
                      <p className="mt-1 text-xs leading-relaxed text-stone-600">
                        {asset.description}
                      </p>
                    </div>
                  </div>

                  <a
                    href={asset.href}
                    download={asset.filename}
                    className={`mt-4 inline-flex w-full items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium transition ${
                      asset.primary
                        ? 'bg-stone-900 text-white hover:bg-stone-800'
                        : 'border border-stone-300 bg-stone-50 text-stone-800 hover:bg-stone-100'
                    }`}
                  >
                    <Download className="h-3.5 w-3.5" />
                    下载 {asset.filename}
                  </a>
                </div>
              )
            })}
          </div>
        </section>

        <section aria-label="核心指标" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-stone-200 bg-white p-4">
            <p className="text-xs text-stone-500">全局去重唯一笔记</p>
            <p className="mt-1 font-mono text-2xl font-semibold text-stone-950">
              {formatNumber(stats.total)}
            </p>
          </div>
          <div className="rounded-xl border border-stone-200 bg-white p-4">
            <p className="text-xs text-stone-500">覆盖搜索关键词</p>
            <p className="mt-1 font-mono text-2xl font-semibold text-stone-950">
              {formatNumber(stats.keywords)}
            </p>
          </div>
          <div className="rounded-xl border border-stone-200 bg-white p-4">
            <p className="text-xs text-stone-500">最高单篇点赞</p>
            <p className="mt-1 font-mono text-2xl font-semibold text-stone-950">
              {formatNumber(stats.maxLikes)}
            </p>
          </div>
          <div className="rounded-xl border border-stone-200 bg-white p-4">
            <p className="text-xs text-stone-500">点赞中位数</p>
            <p className="mt-1 font-mono text-2xl font-semibold text-stone-950">
              {formatNumber(stats.medianLikes)}
            </p>
          </div>
        </section>

        <section aria-label="在线检索全量数据" className="overflow-hidden rounded-xl border border-stone-200 bg-white">
          <div className="border-b border-stone-200 p-4 sm:p-5">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-base font-semibold text-stone-950">全量笔记在线检索与筛选导出</h2>
                <p className="mt-0.5 text-xs text-stone-500">
                  {loading
                    ? '正在解析 7,110 条记录…'
                    : `当前命中 ${formatNumber(filteredNotes.length)} / ${formatNumber(notes.length)} 条记录`}
                </p>
              </div>
              <button
                type="button"
                disabled={loading || filteredNotes.length === 0}
                onClick={() =>
                  exportNotesCsv(
                    filteredNotes,
                    selectedKeyword === 'ALL'
                      ? 'beijing_hutong_filtered.csv'
                      : `beijing_hutong_${selectedKeyword}.csv`,
                  )
                }
                className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3.5 py-2 text-xs font-medium text-stone-800 transition hover:bg-stone-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Download className="h-3.5 w-3.5" />
                导出当前筛选结果 ({formatNumber(filteredNotes.length)} 条)
              </button>
            </div>

            <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="relative block">
                <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-stone-400" />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => handleFilterChange(setQuery, e.target.value)}
                  placeholder="搜索标题、作者、词、Note ID…"
                  className="w-full rounded-lg border border-stone-300 bg-stone-50 py-2 pr-3 pl-9 text-sm text-stone-900 placeholder:text-stone-400 focus:border-stone-900 focus:bg-white focus:outline-none"
                />
              </label>

              <label className="relative block">
                <Filter className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-stone-400" />
                <select
                  value={selectedKeyword}
                  onChange={(e) => handleFilterChange(setSelectedKeyword, e.target.value)}
                  aria-label="按来源关键词筛选"
                  className="w-full rounded-lg border border-stone-300 bg-stone-50 py-2 pr-3 pl-9 text-sm text-stone-900 focus:border-stone-900 focus:bg-white focus:outline-none"
                >
                  <option value="ALL">全部 47 个来源搜索词</option>
                  {keywordCounts.map(([kw, count]) => (
                    <option key={kw} value={kw}>
                      {kw} ({count})
                    </option>
                  ))}
                </select>
              </label>

              <select
                value={minLikes}
                onChange={(e) => handleFilterChange(setMinLikes, Number(e.target.value))}
                aria-label="最低点赞筛选"
                className="w-full rounded-lg border border-stone-300 bg-stone-50 px-3 py-2 text-sm text-stone-900 focus:border-stone-900 focus:bg-white focus:outline-none"
              >
                <option value={0}>点赞数：全部</option>
                <option value={100}>点赞数：&gt;= 100</option>
                <option value={1000}>点赞数：&gt;= 1,000</option>
                <option value={10000}>点赞数：&gt;= 10,000</option>
              </select>

              <select
                value={sortBy}
                onChange={(e) => handleFilterChange(setSortBy, e.target.value as SortKey)}
                aria-label="排序方式"
                className="w-full rounded-lg border border-stone-300 bg-stone-50 px-3 py-2 text-sm text-stone-900 focus:border-stone-900 focus:bg-white focus:outline-none"
              >
                <option value="likes_desc">按点赞数从高到低</option>
                <option value="collects_desc">按收藏数从高到低</option>
                <option value="comments_desc">按评论数从高到低</option>
                <option value="rank_asc">按原始采集排名</option>
              </select>
            </div>
          </div>

          {loading ? (
            <div className="flex items-center justify-center gap-2 py-20 text-sm text-stone-500">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载全量 7,110 条笔记数据…
            </div>
          ) : error ? (
            <div className="px-6 py-16 text-center">
              <p className="text-sm font-medium text-red-700">{error}</p>
              <p className="mt-1 text-xs text-stone-500">你仍可直接点击上方按钮下载完整 CSV 文件。</p>
            </div>
          ) : pageRows.length === 0 ? (
            <div className="px-6 py-16 text-center text-sm text-stone-500">
              当前筛选条件下没有匹配的笔记记录。
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[760px] border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-stone-200 bg-stone-50 text-xs font-medium text-stone-500">
                      <th className="px-4 py-3 text-right">排名</th>
                      <th className="px-4 py-3">来源词</th>
                      <th className="px-4 py-3">标题</th>
                      <th className="px-4 py-3">作者</th>
                      <th className="px-4 py-3 text-right">点赞</th>
                      <th className="px-4 py-3 text-right">收藏</th>
                      <th className="px-4 py-3 text-right">评论</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-stone-100">
                    {pageRows.map((note) => (
                      <tr key={note.noteId} className="hover:bg-stone-50/80">
                        <td className="px-4 py-3 text-right font-mono text-xs text-stone-500">
                          {note.rank}
                        </td>
                        <td className="px-4 py-3 whitespace-nowrap">
                          <span className="inline-block rounded bg-stone-100 px-2 py-0.5 text-xs text-stone-700">
                            {note.searchKeyword}
                          </span>
                        </td>
                        <td className="max-w-md px-4 py-3">
                          <a
                            href={note.noteUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="group inline-flex items-start gap-1 font-medium text-stone-900 hover:text-stone-600"
                          >
                            <span className="line-clamp-2">{note.title}</span>
                            <ExternalLink className="mt-0.5 h-3.5 w-3.5 shrink-0 opacity-40 group-hover:opacity-100" />
                          </a>
                        </td>
                        <td className="px-4 py-3 text-xs text-stone-600 whitespace-nowrap">
                          {note.authorNickname || '-'}
                        </td>
                        <td className="px-4 py-3 text-right font-mono text-xs font-medium text-stone-900">
                          {formatNumber(note.likedCount)}
                        </td>
                        <td className="px-4 py-3 text-right font-mono text-xs text-stone-600">
                          {formatNumber(note.collectedCount)}
                        </td>
                        <td className="px-4 py-3 text-right font-mono text-xs text-stone-600">
                          {formatNumber(note.commentCount)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-col items-center justify-between gap-3 border-t border-stone-200 bg-stone-50 px-4 py-3 text-xs text-stone-600 sm:flex-row">
                <span>
                  第 {safePage} / {totalPages} 页 · 显示第{' '}
                  {formatNumber((safePage - 1) * PAGE_SIZE + 1)} -{' '}
                  {formatNumber(Math.min(safePage * PAGE_SIZE, filteredNotes.length))} 条，共{' '}
                  {formatNumber(filteredNotes.length)} 条
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={safePage <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    className="inline-flex items-center gap-1 rounded-md border border-stone-300 bg-white px-2.5 py-1.5 font-medium text-stone-700 hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    上一页
                  </button>
                  <button
                    type="button"
                    disabled={safePage >= totalPages}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                    className="inline-flex items-center gap-1 rounded-md border border-stone-300 bg-white px-2.5 py-1.5 font-medium text-stone-700 hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    下一页
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
      </main>
    </div>
  )
}
