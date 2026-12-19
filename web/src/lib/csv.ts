export interface NoteRecord {
  rank: number
  searchKeyword: string
  noteId: string
  title: string
  authorNickname: string
  authorId: string
  likedCountRaw: string
  likedCount: number
  collectedCount: number
  commentCount: number
  noteType: string
  noteUrl: string
  coverUrl: string
}

export function isSafeNoteUrl(url: string): boolean {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' && parsed.hostname === 'www.xiaohongshu.com'
  } catch {
    return false
  }
}

export function parseCsvRows(csvText: string): string[][] {
  const clean = csvText.charCodeAt(0) === 0xfeff ? csvText.slice(1) : csvText
  const rows: string[][] = []
  let row: string[] = []
  let field = ''
  let inQuotes = false

  for (let i = 0; i < clean.length; i += 1) {
    const ch = clean[i]
    if (inQuotes) {
      if (ch === '"') {
        if (clean[i + 1] === '"') {
          field += '"'
          i += 1
        } else {
          inQuotes = false
        }
      } else {
        field += ch
      }
    } else if (ch === '"') {
      inQuotes = true
    } else if (ch === ',') {
      row.push(field)
      field = ''
    } else if (ch === '\r') {
      if (clean[i + 1] === '\n') {
        i += 1
      }
      row.push(field)
      rows.push(row)
      row = []
      field = ''
    } else if (ch === '\n') {
      row.push(field)
      rows.push(row)
      row = []
      field = ''
    } else {
      field += ch
    }
  }

  if (field.length > 0 || row.length > 0) {
    row.push(field)
    rows.push(row)
  }

  return rows
}

export function parseNotesCsv(csvText: string): NoteRecord[] {
  const rows = parseCsvRows(csvText)
  if (rows.length < 2) return []

  const header = rows[0]
  const colIndex = new Map<string, number>()
  header.forEach((name, idx) => colIndex.set(name.trim(), idx))

  const get = (cells: string[], key: string): string => {
    const idx = colIndex.get(key)
    return idx === undefined ? '' : (cells[idx] ?? '')
  }

  const notes: NoteRecord[] = []
  for (let i = 1; i < rows.length; i += 1) {
    const cells = rows[i]
    if (cells.length === 1 && cells[0].trim() === '') continue
    const noteId = get(cells, 'note_id')
    if (!noteId) continue
    const rawUrl = get(cells, 'note_url')
    notes.push({
      rank: Number.parseInt(get(cells, 'rank'), 10) || i,
      searchKeyword: get(cells, 'search_keyword'),
      noteId,
      title: get(cells, 'title') || '(无文字标题)',
      authorNickname: get(cells, 'author_nickname'),
      authorId: get(cells, 'author_id'),
      likedCountRaw: get(cells, 'liked_count_raw'),
      likedCount: Number.parseInt(get(cells, 'liked_count'), 10) || 0,
      collectedCount: Number.parseInt(get(cells, 'collected_count'), 10) || 0,
      commentCount: Number.parseInt(get(cells, 'comment_count'), 10) || 0,
      noteType: get(cells, 'note_type'),
      noteUrl: isSafeNoteUrl(rawUrl) ? rawUrl : `https://www.xiaohongshu.com/explore/${encodeURIComponent(noteId)}`,
      coverUrl: get(cells, 'cover_url'),
    })
  }
  return notes
}

export function exportNotesCsv(notes: NoteRecord[], filename: string): void {
  const escapeCell = (val: string | number): string => {
    const text = String(val)
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }

  const headers = [
    'rank',
    'search_keyword',
    'note_id',
    'title',
    'author_nickname',
    'author_id',
    'liked_count_raw',
    'liked_count',
    'collected_count',
    'comment_count',
    'note_type',
    'note_url',
    'cover_url',
  ]

  const lines = [
    headers.join(','),
    ...notes.map((n) =>
      [
        n.rank,
        n.searchKeyword,
        n.noteId,
        n.title,
        n.authorNickname,
        n.authorId,
        n.likedCountRaw,
        n.likedCount,
        n.collectedCount,
        n.commentCount,
        n.noteType,
        n.noteUrl,
        n.coverUrl,
      ]
        .map(escapeCell)
        .join(','),
    ),
  ]

  const blob = new Blob(['\uFEFF' + lines.join('\r\n')], {
    type: 'text/csv;charset=utf-8;',
  })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}
