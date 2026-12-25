export type Area = { left: number; top: number; width: number; height: number }
export type Card = { page: number; prompt: string; answer?: string; area?: Area }
export type Leaf = Card & {
  id: string
  parent?: string
  quote: string
  answer: string
  ai: boolean
}
export type Reading = {
  page: number
  image: string | null
  words: [number, number, number, number, string][]
  text: string
  outline: { page: number; title: string }[]
  unit: string
  points: { term: string; quote: string; prompt: string }[]
  wrong: Card[]
  exercises: Card[]
}
export type Journal = {
  page: number
  notes: Record<number, string>
  stars: number[]
  branches: Leaf[]
  cards: Card[]
}
export function restore(key: string): Journal {
  try {
    const j = JSON.parse(localStorage.getItem(key) || 'null')
    if (
      j &&
      Number.isInteger(j.page) &&
      Array.isArray(j.stars) &&
      Array.isArray(j.branches) &&
      Array.isArray(j.cards) &&
      j.notes &&
      typeof j.notes === 'object' &&
      [...j.cards, ...j.branches].every(
        v => typeof v?.prompt === 'string' && Number.isInteger(v.page)
      ) &&
      Object.values(j.notes).every(v => typeof v === 'string')
    )
      return j
  } catch {}
  return { page: 0, notes: {}, stars: [], branches: [], cards: [] }
}
export function locate(words: Reading['words'], text: string) {
  const normalize = (s: string) => s.replace(/\s+/g, '')
  const needle = normalize(text)
  if (!needle) return
  const start = words
    .map(w => normalize(w[4]))
    .join('')
    .indexOf(needle)
  if (start < 0) return
  let pos = 0,
    left = 1,
    top = 1,
    right = 0,
    bottom = 0
  for (const [l, t, x, y, s] of words) {
    if (pos >= start + needle.length) break
    pos += normalize(s).length
    if (pos <= start) continue
    left = Math.min(left, l)
    top = Math.min(top, t)
    right = Math.max(right, x)
    bottom = Math.max(bottom, y)
  }
  return { left, top, width: right - left, height: bottom - top }
}
export function guide(p: Reading['points'][number]) {
  if (/^\d/.test(p.term)) return '数量关系'
  if (/是指|定义为|称为|指的是|是由|是用来|表示/.test(p.quote)) return p.term
  if (/如果|只有|当|假如|前提|条件|范围内/.test(p.quote)) return '适用条件'
  return p.term.length > 6 ? '案例线索' : p.term
}
export function reflect(p: Reading['points'][number]) {
  if (/^\d/.test(p.term)) return '把 ' + p.term + ' 换成另一个数，哪一步计算会改变？'
  if (p.quote.includes('最高收益'))
    return '划出所有互斥的备选方案。只能选一个时，为什么要比较收益，而不能把它们相加？'
  if (p.quote.includes('总成本增量')) return '先分别写出增产前后的总成本，两者相差多少？'
  if (p.quote.includes('不随产量'))
    return '保持总额不变，产量翻倍后，每件产品分摊的金额会怎样变化？'
  if (guide(p) === '适用条件') return '如果去掉这条条件，原结论还能成立吗？'
  return '遮住原句，试着补全　' + p.prompt
}
export function selectedText(words: Reading['words'], r: Area) {
  return words
    .filter(
      ([l, t, x, y]) => x > r.left && l < r.left + r.width && y > r.top && t < r.top + r.height
    )
    .map(w => w[4])
    .join(' ')
    .slice(0, 500)
}
export function tree(nodes: Leaf[]) {
  const out: { leaf: Leaf; depth: number }[] = []
  const seen = new Set<string>()
  function visit(parent?: string, depth = 0) {
    for (const leaf of nodes)
      if (leaf.parent === parent && !seen.has(leaf.id)) {
        seen.add(leaf.id)
        out.push({ leaf, depth })
        visit(leaf.id, depth + 1)
      }
  }
  visit()
  return out
}
export function localAnswer(data: Reading, question: string, quote: string) {
  const terms = data.points.filter(p => question.includes(p.term) || quote.includes(p.term))
  const lines = data.text
    .split(/[\n。！？]/)
    .map(v => v.trim())
    .filter(v => v.length > 5)
  const tokens = question.match(/[a-zA-Z]{3,}|(?=([\u4e00-\u9fff]{2}))/g)
  const pairs = new Set([...question.matchAll(/(?=([\u4e00-\u9fff]{2}))/g)].map(m => m[1]))
  for (const word of tokens || []) if (word) pairs.add(word)
  const matches = lines
    .map(line => ({ line, n: [...pairs].filter(s => line.includes(s)).length }))
    .filter(x => x.n)
    .sort((a, b) => b.n - a.n)
  if (terms.length > 1)
    return (
      '对照这几处定义，分别找出条件和结果。\n\n' +
      terms
        .slice(0, 4)
        .map(p => p.term + '　' + p.quote)
        .join('\n\n')
    )
  if (terms.length) return terms[0].quote + '\n\n试着遮住关键词，补全这句话。\n' + terms[0].prompt
  if (matches.length)
    return (
      '本页与问题相关的原句\n' +
      matches
        .slice(0, 2)
        .map(x => x.line)
        .join('\n')
    )
  return '本页未找到直接对应的解释。请补充具体术语、条件或公式，再核对原文。'
}
export function exportNotes(j: Journal, d: Reading) {
  const lines = ['# 合卷研读笔记']
  for (const { page, title } of d.outline) {
    const branches = tree(j.branches).filter(x => x.leaf.page === page)
    const cards = j.cards.filter(c => c.page === page)
    if (!j.notes[page] && !branches.length && !j.stars.includes(page) && !cards.length) continue
    lines.push(
      '## 第 ' + page + ' ' + d.unit + '　' + title + (j.stars.includes(page) ? ' ★' : ''),
      j.notes[page] || ''
    )
    for (const { leaf, depth } of branches)
      lines.push('  '.repeat(depth) + '- ' + leaf.prompt, leaf.answer)
    for (const c of cards) lines.push('练习　' + c.prompt, c.answer || '')
  }
  const a = document.createElement('a')
  a.href = URL.createObjectURL(
    new Blob([lines.join('\n\n')], { type: 'text/markdown;charset=utf-8' })
  )
  a.download = '合卷研读笔记.md'
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
