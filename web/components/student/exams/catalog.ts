import type { PublicPaper } from '../shared'
import { bank } from './bank'
import { type Bank, type Question, type Run, newRun } from './domain'

export const cetLevels = ['英语四级', '英语六级']
export type Edition = {
  id: string
  subject: string
  title: string
  subtitle?: string
  source: '真题' | '原创练习' | '私人试卷' | '公开目录'
  questions: Question[]
  external?: PublicPaper
  year?: number
  month?: number
  paper?: number
}

export function publicId(p: PublicPaper) {
  return [p.subject === '英语四级' ? 4 : 6, p.year, p.month, p.paper].join('-')
}
export function sheetKey(p: PublicPaper) {
  return [p.subject, p.year, p.month, p.paper].join('-')
}

const editions = ['合集', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十']
function real(subject: string, year: number, month: number, paper: number): Edition {
  return {
    id: [subject === '英语四级' ? 4 : 6, year, month, paper].join('-'),
    title:
      year +
      '年' +
      month +
      '月大学' +
      subject +
      '真题' +
      (paper ? '卷（' + (editions[paper] || paper) + '）' : '合集'),
    subject,
    year,
    month,
    paper,
    source: '真题',
    questions: [],
  }
}
// The same prompt may occur in multiple places. Position, not the text, identifies a published item.
export function catalog(
  published: Question[],
  publicPapers: PublicPaper[],
  mine: Question[]
): Edition[] {
  const official = new Map<string, Edition>()
  for (const q of published) {
    if (!cetLevels.includes(q.subject) || !q.year || !q.month || !q.paper || !q.position) continue
    const item = real(q.subject, q.year, q.month, q.paper)
    if (!official.has(item.id)) official.set(item.id, item)
    official.get(item.id)!.questions.push(q)
  }
  for (const item of official.values()) item.questions.sort((a, b) => a.position! - b.position!)
  for (const p of publicPapers) {
    if (!cetLevels.includes(p.subject)) continue
    const item = real(p.subject, p.year, p.month, p.paper)
    if (!official.has(item.id)) official.set(item.id, { ...item, source: '公开目录', external: p })
  }
  const sorted = [...official.values()].sort(
    (a, b) =>
      b.year! - a.year! ||
      b.month! - a.month! ||
      a.subject.localeCompare(b.subject, 'zh-CN') ||
      (a.paper || 99) - (b.paper || 99)
  )
  const bundles = new Map<string, Edition>()
  for (const q of mine) {
    if (!cetLevels.includes(q.subject)) continue
    const id = 'private-' + q.subject + '-' + (q.bundle || q.source)
    if (!bundles.has(id))
      bundles.set(id, {
        id,
        subject: q.subject,
        title: q.source,
        subtitle: q.subject,
        source: '私人试卷',
        questions: [],
      })
    bundles.get(id)!.questions.push(q)
  }
  return [...sorted, ...bundles.values(), ...samples]
}

const chapters = ['听力', '阅读理解', '词汇', '语法', '翻译', '写作']
const samples: Edition[] = [
  '综合练习（一）',
  '听力训练',
  '阅读理解',
  '词汇与语法',
  '翻译训练',
  '写作训练',
].flatMap((section, i) =>
  cetLevels
    .map(subject => {
      const questions = bank
        .filter(q => q.subject === subject && (!i || section.includes(q.chapter)))
        .sort((a, b) => chapters.indexOf(a.chapter) - chapters.indexOf(b.chapter))
      return {
        id: 'sample-' + subject + '-' + i,
        subject,
        title: '大学' + subject + section,
        source: '原创练习' as const,
        questions,
      }
    })
    .filter(e => e.questions.length > 0)
)
export function matches(item: Edition, query: string) {
  if (!query.trim()) return true
  const when = query.trim().match(/^(20\d{2})(?:[年./\s-]*([01]?\d)月?)?(?:年|$|\s)/)
  if (when && (Number(when[1]) !== item.year || (when[2] && Number(when[2]) !== item.month)))
    return false
  const terms = when ? query.trim().slice(when[0].length) : query
  const normalize = (s: string) => s.toLowerCase().replace(/[年\s.\-/月]/g, '')
  const text = normalize(
    [
      item.title,
      item.subject,
      item.source,
      item.external?.source,
      item.subject === '英语四级' ? 'CET4' : 'CET6',
      item.paper ? '第' + item.paper + '套' : '',
      ...item.questions.map(q => q.chapter + ' ' + q.stem),
    ].join(' ')
  )
  return terms
    .trim()
    .split(/\s+/)
    .every(w => text.includes(normalize(w)))
}
export function suspend(data: Bank): Bank {
  const r = data.run
  if (!r?.folio) return data
  const drafts = (data.drafts || []).filter(d => d.folio !== r.folio)
  if (r.finished === undefined && (r.answers.some(Boolean) || r.scratch || r.flags?.length))
    drafts.unshift(r)
  return { ...data, run: null, drafts }
}
export function openEdition(data: Bank, item: Edition, now: number): Bank {
  const old = suspend(data)
  const run = old.drafts?.find(r => r.folio === item.id) ?? {
    ...newRun(item.questions, item.title, now),
    folio: item.id,
  }
  return { ...old, drafts: old.drafts?.filter(r => r.folio !== item.id), run }
}
export function resume(data: Bank, draft: Run): Bank {
  return { ...data, run: draft, drafts: data.drafts?.filter(d => d.folio !== draft.folio) }
}
