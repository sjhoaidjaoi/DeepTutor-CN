export const types = [
  '课程成绩',
  '学习时长',
  '竞赛获奖',
  '获得证书',
  '科研经历',
  '项目经历',
  '社会实践',
] as const
export type Entry = {
  date: string
  title: string
  type: (typeof types)[number]
  summary: string
  score: number
  credits: number
  id: string
}
export type GrowthData = { entries: Entry[]; target: number }
export const initialGrowth: GrowthData = { entries: [], target: 3.5 }
export const grade = (x: number) => (x < 60 ? 0 : Math.min(4, (x - 50) / 10))
export function gpa(entries: Entry[], target: number, extra = 0) {
  const rows = entries.filter(x => x.type === '课程成绩')
  const credits = rows.reduce((sum, x) => sum + x.credits, 0)
  const total = rows.reduce((sum, x) => sum + x.credits * grade(x.score), 0)
  return {
    credits,
    average: credits ? total / credits : null,
    required: extra > 0 ? (target * (credits + extra) - total) / extra : null,
  }
}
export function citation(
  style: string,
  author: string,
  title: string,
  pub: string,
  year: string,
  link: string
) {
  return style === 'APA'
    ? author + ' (' + year + '). ' + title + '. ' + pub + '. ' + link
    : author + '. ' + title + '[J]. ' + pub + ', ' + year + '. ' + link
}
export function tex(text: string) {
  return text
    .normalize('NFKC')
    .replace(
      /[×÷≤≥≠≈∞π√∑∫±αβθ]/g,
      x =>
        '\\' +
        (
          {
            '×': 'times',
            '÷': 'div',
            '≤': 'le',
            '≥': 'ge',
            '≠': 'ne',
            '≈': 'approx',
            '∞': 'infty',
            π: 'pi',
            '√': 'sqrt',
            '∑': 'sum',
            '∫': 'int',
            '±': 'pm',
            α: 'alpha',
            β: 'beta',
            θ: 'theta',
          } as Record<string, string>
        )[x] +
        ' '
    )
    .replace(/\s+/g, ' ')
    .trim()
}
