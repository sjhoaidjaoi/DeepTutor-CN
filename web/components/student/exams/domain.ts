export const levels = ['基础', '进阶', '挑战'] as const
export const kinds = ['单选', '听力', '翻译', '写作', '简答'] as const
export type Question = {
  id: string
  subject: string
  chapter: string
  stem: string
  options: string[]
  answer: string
  explanation: string
  source: string
  difficulty: (typeof levels)[number]
  kind: (typeof kinds)[number]
  month?: number
  paper?: number
  position?: number
  bundle?: string
  passage?: string
  section?: string
  audio?: string
  year?: number
  transcript?: string
  url?: string
}

export const letter = (i: number) => String.fromCharCode(65 + i)
export const objective = (q: Question) => q.kind === '单选' || q.kind === '听力'
const normalized = (s: string) => s.normalize('NFKC').replace(/\s+/g, ' ').trim()
export const fingerprint = (q: Question) =>
  JSON.stringify([normalized(q.stem), normalized(q.transcript || '')])

export function validate(q: Question): string {
  for (const key of ['subject', 'chapter', 'stem', 'answer', 'explanation', 'source'] as const) {
    if (typeof q[key] !== 'string' || !q[key].trim())
      return '请补齐科目、章节、题干、答案、解析和来源'
    if (q[key].length > (['stem', 'answer', 'explanation'].includes(key) ? 4000 : 120))
      return '题干、答案和解析各限 4000 字，其他字段限 120 字'
  }
  if (!levels.includes(q.difficulty) || !kinds.includes(q.kind)) return '请核对题型和难度'
  if (
    q.year !== undefined &&
    (!Number.isInteger(q.year) || q.year < 1900 || q.year > new Date().getFullYear())
  )
    return '年份超出范围'
  if (!Array.isArray(q.options)) return '选项应为数组'
  if (objective(q)) {
    if (
      q.options.length < 2 ||
      q.options.length > 15 ||
      q.options.some(o => typeof o !== 'string' || !o.trim() || o.length > 1000)
    )
      return '需要 2 至 15 个非空选项，每项限 1000 字'
    if (new Set(q.options.map(normalized)).size !== q.options.length) return '存在重复选项'
    if (!q.options.some((_, i) => letter(i) === q.answer)) return '答案必须是现有选项的单个大写字母'
  } else if (q.options.length) return '主观题无需选项'
  if (q.kind === '听力' && !q.transcript?.trim()) return '听力题需提供听力原文'
  if (q.transcript && q.transcript.length > 4000) return '听力原文限 4000 字'
  return ''
}

export function unique(items: Question[]): Question[] {
  const seen = new Set<string>()
  const ids = new Set<string>()
  return items.filter(q => {
    // Shared stems across published sets still have distinct answer histories.
    const key = q.year && q.month && q.paper && q.position ? 'edition:' + q.id : fingerprint(q)
    if (seen.has(key) || ids.has(q.id)) return false
    seen.add(key)
    ids.add(q.id)
    return true
  })
}

export const template =
  '科目：英语四级\n章节：词汇\n题干：The train arrived ___ time despite the rain.\nA. in front of\nB. on\nC. by the\nD. over\n答案：B\n解析：on time 表示准时。\n来源：个人词汇练习'
const labels: Record<string, string> = {
  科目: 'subject',
  章节: 'chapter',
  题干: 'stem',
  题目: 'stem',
  答案: 'answer',
  参考答案: 'answer',
  解析: 'explanation',
  来源: 'source',
  听力原文: 'transcript',
  难度: 'difficulty',
  题型: 'kind',
  年份: 'year',
}
const read = (value: unknown) =>
  typeof value === 'string' || typeof value === 'number' ? String(value).trim() : ''
function draft(obj: Record<string, unknown>, subject: string, source: string): Question {
  const options = Array.isArray(obj.options) ? obj.options.map(read) : []
  const kind = read(obj.kind) || (obj.transcript ? '听力' : options.length ? '单选' : '简答')
  const answer = read(obj.answer)
  return {
    id: 'private-' + crypto.randomUUID(),
    subject: read(obj.subject) || subject,
    chapter: read(obj.chapter) || '自建练习',
    kind: kind as Question['kind'],
    difficulty: (read(obj.difficulty) || '基础') as Question['difficulty'],
    stem: read(obj.stem),
    answer: kind === '单选' || kind === '听力' ? answer.toUpperCase() : answer,
    options,
    explanation: read(obj.explanation),
    source: read(obj.source) || source,
    ...(read(obj.year) ? { year: Number(read(obj.year)) || 0 } : {}),
    ...(kind === '听力' ? { transcript: read(obj.transcript) } : {}),
  }
}

function parseBlock(raw: string) {
  const obj: Record<string, string> = {}
  const options: string[] = []
  let current = 'stem'
  for (const line of raw
    .split(/\r?\n/)
    .map(s => s.trim())
    .filter(Boolean)) {
    const label = line.match(
      /^(科目|章节|题干|题目|答案|参考答案|解析|来源|听力原文|难度|题型|年份)[：:]\s*(.*)$/
    )
    const choice = line.match(/^([A-O])[.．、)）:：]\s*(.*)$/)
    if (label) {
      current = labels[label[1]]
      if (Object.hasOwn(obj, current))
        throw new Error('同一题出现重复字段，请用单独一行 --- 分隔多题')
      obj[current] = label[2]
    } else if (choice) {
      if (choice[1] !== letter(options.length))
        throw new Error('选项应按 A、B、C 顺序排列，每题需用单独一行 --- 分隔')
      options.push(choice[2])
      current = 'options'
    } else if (current === 'options') options[options.length - 1] += ' ' + line
    else obj[current] = [obj[current], line].filter(Boolean).join('\n')
  }
  return { ...obj, options }
}

export function parseImport(raw: string, subject: string, source = '私人试卷') {
  if (!raw.trim() || raw.length > 160000) throw new Error('请输入 1 至 160000 字的试题文本')
  let rows: unknown[]
  if (/^\s*[\[{]/.test(raw)) {
    let json: unknown
    try {
      json = JSON.parse(raw)
    } catch {
      throw new Error('JSON 格式有误，请检查引号与逗号')
    }
    rows = Array.isArray(json) ? json : [json]
  } else
    rows = raw
      .trim()
      .split(/^\s*---+\s*$/m)
      .filter(s => s.trim())
      .map(parseBlock)
  if (!rows.length || rows.length > 100) throw new Error('每次可导入 1 至 100 题')
  return rows.map(row => {
    if (!row || typeof row !== 'object' || Array.isArray(row)) throw new Error('每一题需为独立对象')
    return draft(row as Record<string, unknown>, subject, source)
  })
}

export type Extraction = {
  tracks: { name: string; url: string }[]
  graded: number
  missing: number[]
  alternate?: boolean
  stale?: boolean
  url: string
}
export type Run = {
  extracted?: Extraction
  audioMarks?: Record<string, Record<number, number>>
  title: string
  questions: Question[]
  start: number
  deadline: number
  index: number
  answers: string[]
  folio?: string
  originalNumbers?: number[]
  scratch?: string
  flags?: number[]
  finished?: number
  self?: Record<number, boolean>
}
export type Summary = {
  title: string
  at: number
  total: number
  correct: number
  objective: number
  seconds: number
}
export type Stats = { attempts: number; misses: number; wrong: boolean }
export type Revision = {
  id: string
  title: string
  kind: '写作' | '翻译'
  stem: string
  original: string
  draft: string
  at: number
  done: boolean
}

export type Bank = {
  causes?: Record<string, string>
  revisions?: Revision[]
  archived?: Question[]
  privateQuestions: Question[]
  favorites: string[]
  records: Record<string, Stats>
  recent: Summary[]
  drafts?: Run[]
  run: Run | null
}
export const initial: Bank = {
  privateQuestions: [],
  favorites: [],
  records: {},
  recent: [],
  run: null,
}
export const newRun = (questions: Question[], title: string, start: number, minutes = 0): Run => ({
  title,
  questions,
  start,
  deadline: minutes ? start + minutes * 60000 : 0,
  index: 0,
  answers: questions.map(() => ''),
})
// PDF and backup transcriptions use different IDs for the same edition position.
function archiveKey(q: Pick<Question, 'id'>) {
  return q.id.replace(/^(cet-[46]-20[0-9]{2}-[0-9]{1,2}-[123])-[bp]-([0-9]{1,2})$/, '$1-$2')
}

export function finish(state: Bank, now: number): Bank {
  const r = state.run
  if (!r || r.finished !== undefined) return state
  const at = r.deadline ? Math.min(r.deadline, now) : now
  const records = { ...state.records }
  // Keep historical scores by source. In the practice bank only the latest
  // transcription of each submitted position may be offered for another try.
  const submitted = new Map<string, Question>()
  const favorites = new Set(state.favorites)
  if (r.extracted) {
    for (const q of r.questions) {
      if (objective(q)) submitted.set(archiveKey(q), q)
    }
    for (const id of state.favorites) {
      const latest = submitted.get(archiveKey({ id }))
      if (latest && latest.answer && latest.id !== id) {
        favorites.delete(id)
        favorites.add(latest.id)
      }
    }
  }
  const result: Summary = {
    title: r.title,
    at,
    correct: 0,
    total: r.questions.length,
    objective: 0,
    seconds: Math.max(0, Math.floor((at - r.start) / 1000)),
  }
  r.questions.forEach((q, i) => {
    if (!objective(q) || !q.answer) return
    result.objective++
    const wrong = q.answer !== r.answers[i]
    if (!wrong) result.correct++
    records[q.id] = tally(state.records[q.id], wrong)
  })
  return {
    ...state,
    favorites: r.extracted ? Array.from(favorites) : state.favorites,
    archived: r.extracted
      ? unique([
          ...r.questions.filter(
            q => Boolean(q.answer) && (records[q.id]?.wrong || favorites.has(q.id))
          ),
          ...(state.archived || []).filter(q => !submitted.has(archiveKey(q))),
        ])
      : state.archived,
    run: { ...r, finished: at, index: 0 },
    recent: [result, ...state.recent].slice(0, 50),
    records,
  }
}
function tally(prev: Stats | undefined, wrong: boolean): Stats {
  return { attempts: (prev?.attempts || 0) + 1, misses: (prev?.misses || 0) + Number(wrong), wrong }
}
export function mark(state: Bank, correct: boolean): Bank {
  const r = state.run
  if (
    !r ||
    r.finished === undefined ||
    objective(r.questions[r.index]) ||
    r.self?.[r.index] !== undefined
  )
    return state
  const q = r.questions[r.index]
  const id = q.id
  return {
    ...state,
    archived: r.extracted && !correct ? unique([q, ...(state.archived || [])]) : state.archived,
    run: { ...r, self: { ...r.self, [r.index]: correct } },
    records: { ...state.records, [id]: tally(state.records[id], !correct) },
  }
}
export function answerAt(state: Bank, value: string, now: number): Bank {
  const r = state.run
  if (!r || r.finished !== undefined) return state
  if (r.deadline && now >= r.deadline) return finish(state, now)
  return { ...state, run: { ...r, answers: r.answers.map((a, i) => (i === r.index ? value : a)) } }
}

export const modes = [
  '顺序练习',
  '随机练习',
  '章节练习',
  '专项训练',
  '历年试卷',
  '模拟考试',
  '错题重练',
  '收藏练习',
  '智能组卷',
  '每日一练',
  '自选组卷',
] as const
export type Mode = (typeof modes)[number]
export function arrange(
  items: Question[],
  state: Bank,
  mode: Mode,
  seedText: string,
  chosen: string[]
) {
  const list = items.slice()
  switch (mode) {
    case '历年试卷':
      return list.filter(q => q.year)
    case '错题重练':
      return list.filter(q => state.records[q.id]?.wrong)
    case '收藏练习':
      return list.filter(q => state.favorites.includes(q.id))
    case '自选组卷':
      return list.filter(q => chosen.includes(q.id))
    case '智能组卷': {
      const weakness = (q: Question) => {
        const s = state.records[q.id]
        return !s ? 1 : Number(s.wrong) * 2 + s.misses / (s.attempts + 1)
      }
      return list.sort((a, b) => weakness(b) - weakness(a))
    }
    case '每日一练':
    case '随机练习': {
      let seed = Array.from(seedText).reduce((n, c) => (Math.imul(n, 31) + c.charCodeAt(0)) | 0, 0)
      for (let i = list.length - 1; i > 0; i--) {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0
        const j = Math.floor((seed / 4294967296) * (i + 1))
        ;[list[i], list[j]] = [list[j], list[i]]
      }
      return mode === '每日一练' ? list.slice(0, 5) : list
    }
    default:
      return list
  }
}
