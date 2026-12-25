export const DAY = 86400000
export const confidence = ['没把握', '有点把握', '很确定'] as const
export const topics = ['条件概率', '不放回抽样', '独立重复试验'] as const
export const phases = ['首次判断', '换题验证', '隔日复测'] as const
export type Attempt = { choice: number; confidence: number; at: number; correction?: number }
export type History = Attempt[][]
export type Option = {
  value: string
  math: string
  reason: string
}
export type Problem = {
  title: string
  stem: string
  ask: string
  choices: Option[]
  correct: number
  // Each entry represents one equally likely outcome, before any conditioning.
  marks: number[]
  labels: string[]
  views: { name: string; space: number[]; match: number[]; detail: string }[]
  takeaway: string
}

function option(a: number, b: number, reason: string): Option {
  return { value: +((a * 100) / b).toFixed(2) + '%', math: a + ' / ' + b, reason }
}
function problem(t: number, p: number): Problem {
  const grid = Array.from({ length: 100 }, (_, i) => i)
  if (t === 0) {
    const [title, stem, ask, all, hit, extra, yes, flag, unit] = [
      [
        '被标记的报告，真的有错吗？',
        '100 份实验报告中，20 份有误。系统标记了其中 16 份，还误标了 24 份正确的报告。',
        '从被标记的报告中随机抽一份，它确实有误的概率是多少？',
        20,
        16,
        24,
        '有误',
        '被标记',
        '份报告',
      ],
      [
        '收到提醒，就会迟到吗？',
        '100 班校车里，30 班晚点。系统对 24 班晚点车和 16 班准点车发出了提醒。',
        '在收到提醒的班次中随机选一班，实际晚点的概率是多少？',
        30,
        24,
        16,
        '晚点',
        '有提醒',
        '班车',
      ],
      [
        '一条推荐，命中需求了吗？',
        '100 篇文献里，40 篇与课题相关。检索器推荐了 30 篇相关文献和 20 篇无关文献。',
        '随机打开一篇推荐文献，它与课题相关的概率是多少？',
        40,
        30,
        20,
        '相关',
        '获推荐',
        '篇文献',
      ],
    ][p] as [string, string, string, number, number, number, string, string, string]
    const n = hit + extra
    const correct = [2, 0, 3][p]
    const choices = [
      option(
        hit,
        all,
        '这个比例回答的是“在' + yes + '的样本中，有多少' + flag + '”。两个条件对调了。'
      ),
      option(hit, 100, '你算出了两件事同时发生的概率，分母还包括未入选的样本。'),
      option(all, 100, '这是全部样本中' + yes + '的比例，还没有用上筛选条件。'),
    ]
    choices.splice(
      correct,
      0,
      option(
        hit,
        n,
        '先把范围缩到' + flag + '的 ' + n + ' ' + unit + '，其中 ' + hit + ' ' + unit + yes + '。'
      )
    )
    return {
      title,
      stem,
      ask,
      choices,
      correct,
      marks: grid.map(i => (i < hit ? 0 : i < n ? 1 : i < n + all - hit ? 2 : 3)),
      labels: [
        flag + '且' + yes + ' ' + hit,
        '仅' + flag + ' ' + extra,
        '仅' + yes + ' ' + (all - hit),
        '其余 ' + (100 - n - all + hit),
      ],
      views: [
        {
          name: flag,
          space: [0, 1],
          match: [0],
          detail: '先限定“' + flag + '”，再数其中' + yes + '的。',
        },
        { name: yes, space: [0, 2], match: [0], detail: '反过来问，分子相同，分母却变了。' },
        {
          name: '全部',
          space: [0, 1, 2, 3],
          match: [0],
          detail: '在全部样本里，两者同时出现的比例。',
        },
      ],
      takeaway: '先圈出“在谁之中”，再找交集。',
    }
  }
  if (t === 1) {
    const n = [4, 5, 3][p]
    const title = ['连抽两张，都能中奖吗？', '抽到的两本书都是小说吗？', '两块芯片都能通过吗？'][p]
    const stem = [
      '10 张签中，4 张有奖。随机抽两次，每次取一张，抽完不放回。',
      '10 本不同的书里有 5 本小说。随机拿出一本，再从剩下的书里随机拿一本。',
      '10 块芯片中有 3 块合格。检测员等概率地依次抽取两块不同的芯片。',
    ][p]
    const ask = [
      '两张签都有奖的概率是多少？',
      '两本都是小说的概率是多少？',
      '两块都合格的概率是多少？',
    ][p]
    const correct = [0, 3, 1][p]
    const choices = [
      option(n * n, 100, '这对应抽完放回。两次抽到同一个对象的情况也算进去了。'),
      option(n, 10, '这只是第一抽命中的概率。还需要第二抽也命中。'),
      option(n * (n - 1), 100, '分子排除了重复对象，分母却保留了。计数规则要一致。'),
    ]
    choices.splice(
      correct,
      0,
      option(
        n * (n - 1),
        90,
        '第一抽命中后，剩下 9 个对象，其中 ' +
          (n - 1) +
          ' 个能命中。两次都命中有 ' +
          n +
          ' × ' +
          (n - 1) +
          ' 种顺序。'
      )
    )
    return {
      title,
      stem,
      ask,
      choices,
      correct,
      marks: grid.map(i => {
        const a = Math.floor(i / 10),
          b = i % 10
        return a === b ? (a < n ? 2 : 3) : a < n && b < n ? 0 : 1
      }),
      labels: [
        '不同且均命中 ' + n * (n - 1),
        '不同且未全中 ' + (90 - n * (n - 1)),
        '同一目标 ' + n,
        '同一非目标 ' + (10 - n),
      ],
      views: [
        {
          name: '不放回',
          space: [0, 1],
          match: [0],
          detail: '行和列分别为第一抽与第二抽。去掉抽到同一对象的对角线。',
        },
        {
          name: '放回',
          space: [0, 1, 2, 3],
          match: [0, 2],
          detail: '允许重复时，对角线也能被抽到。',
        },
      ],
      takeaway: '不放回时，下一抽的总数和目标数都可能改变。',
    }
  }
  const n = [2, 3, 4][p]
  const title = ['投两次，至少投中一次？', '两次尝试，能通过吗？', '两个传感器，有一个报警就够？'][
    p
  ]
  const stem = [
    '小林练习定点投篮，每次命中概率为 20%，两次投篮相互独立。',
    '每次模拟测试通过的概率为 30%，两次测试相互独立。',
    '发生故障时，两个传感器各有 40% 的概率发出警报，且报警事件相互独立。',
  ][p]
  const ask = [
    '两次投篮中至少命中一次的概率是多少？',
    '两次测试中至少通过一次的概率是多少？',
    '发生故障时，至少有一个传感器报警的概率是多少？',
  ][p]
  const k = n * (10 - n),
    correct = [3, 1, 0][p]
  const choices = [
    option(20 * n, 100, '直接相加会把两次均命中的情况重复算一遍。'),
    option(n * n, 100, '这是两次均命中的概率，漏掉了仅命中一次的情况。'),
    option(2 * k, 100, '这是恰好一次。至少一次也包含两次都命中。'),
  ]
  choices.splice(
    correct,
    0,
    option(
      100 - (10 - n) ** 2,
      100,
      '先排除两次都没命中的情况。1 − ' +
        (10 - n) * 10 +
        '% × ' +
        (10 - n) * 10 +
        '% = ' +
        (100 - (10 - n) ** 2) +
        '%。'
    )
  )
  return {
    title,
    stem,
    ask,
    choices,
    correct,
    marks: grid.map(i => (i < 10 * n ? 0 : 2) + (i % 10 < n ? 0 : 1)),
    labels: ['两次均中 ' + n * n, '仅第一中 ' + k, '仅第二中 ' + k, '都没中 ' + (10 - n) ** 2],
    views: [
      {
        name: '至少一次',
        space: [0, 1, 2, 3],
        match: [0, 1, 2],
        detail: '每个点代表 1% 的概率，横纵两个方向分别表示两次试验。',
      },
      {
        name: '恰好一次',
        space: [0, 1, 2, 3],
        match: [1, 2],
        detail: '恰好一次要去掉两次都命中的交集。',
      },
      {
        name: '都没中',
        space: [0, 1, 2, 3],
        match: [3],
        detail: '它和至少一次互为补集，两者加起来恰好是 100%。',
      },
    ],
    takeaway: '看到“至少一次”，先考虑反面是否更好算。',
  }
}
export const bank = topics.map((_, t) => phases.map((_, p) => problem(t, p)))
export const passed = (topic: number, phase: number, a: Attempt) =>
  bank[topic][phase].correct === a.choice
export function verdict(t: number, p: number, a: Attempt) {
  if (!passed(t, p, a)) return a.confidence === 2 ? '很确定，却选错了' : '这个判断还需要订正'
  if (p === 2) return '这次隔日复测答对了'
  if (p === 1) return '换题验证通过了'
  return a.confidence === 2 ? '判断正确，再换一题试试' : '答对了，还可以更有把握'
}
export function due(row: Attempt[]) {
  return row.length === 2 ? row[1].at + DAY : null
}
export const empty = (): History => topics.map(() => [])
export function add(history: History, t: number, p: number, a: Attempt): History {
  const row = history[t]
  if (
    !row ||
    row.length !== p ||
    !bank[t][p] ||
    !Number.isInteger(a.choice) ||
    !bank[t][p].choices[a.choice] ||
    !Number.isInteger(a.confidence) ||
    !confidence[a.confidence] ||
    !Number.isSafeInteger(a.at) ||
    a.at <= 0 ||
    (p > 0 && a.at < (due(row) ?? row[p - 1].at))
  )
    throw new Error('invalid attempt')
  return history.map((r, i) => (i === t ? [...r, a] : r))
}
// Reframe a missed transfer or delayed item. The answer comes from a different view of the same sample.
export function counter(t: number, p: number) {
  const q = bank[t][p]
  const view = q.views[1]
  const matches = q.marks.filter(k => view.match.includes(k)).length
  const total = q.marks.filter(k => view.space.includes(k)).length
  const label = [
    '把条件反过来。在“' + view.name + '”的样本中，“' + q.views[0].name + '”的比例是多少？',
    '如果第一抽后放回，其他条件不变，两次均命中的概率是多少？',
    '如果要求恰好一次命中，概率是多少？',
  ][t]
  return {
    label,
    answer: (100 * matches) / total,
    hint: '在图解里切换到“' + view.name + '”，重新观察高亮的样本。',
  }
}
export function correctMiss(history: History, t: number, p: number, value: number): History {
  const a = history[t]?.[p]
  if (!a || p === 0 || passed(t, p, a) || value !== counter(t, p).answer)
    throw Error('invalid correction')
  return history.map((row, i) =>
    i === t ? row.map((x, j) => (j === p ? { ...x, correction: value } : x)) : row
  )
}
export function save(history: History) {
  return JSON.stringify({ format: 'hejuan-v1', rows: history })
}
export function restore(s: string, now: number) {
  const data = JSON.parse(s)
  if (
    data?.format !== 'hejuan-v1' ||
    !Array.isArray(data.rows) ||
    data.rows.length !== topics.length
  )
    throw new Error('invalid file')
  let history = empty()
  data.rows.forEach((row: Attempt[], t: number) => {
    if (!Array.isArray(row) || row.length > phases.length) throw new Error('invalid topic')
    row.forEach(({ choice, confidence, at, correction }, p) => {
      if (at > now) throw new Error('future attempt')
      history = add(history, t, p, { choice, confidence, at })
      if (correction !== undefined) history = correctMiss(history, t, p, correction)
    })
  })
  return history
}

export type Task = {
  t: number
  p: number
  rank: number
  minutes: number
  action: string
  why: string
  waitUntil?: number
}
// One next action per topic. An unopened delayed test never consumes today's budget.
function nextTask(row: Attempt[], t: number, now: number): Task | null {
  const p = row.length - 1,
    a = row[p]
  if (!a)
    return { t, p: 0, rank: 1, minutes: 2, action: '先测一道', why: '还没判断过，先摸清情况。' }
  const correct = passed(t, p, a),
    confident = a.confidence === 2
  const wait = due(row)
  if (wait !== null && wait <= now)
    return {
      t,
      p: 2,
      rank: 5,
      minutes: 2,
      action: '隔日复测',
      why: '已满 24 小时，先独立答题再看解析。',
    }
  if (!correct && a.correction === undefined)
    return {
      t,
      p,
      rank: confident ? 6 : 4,
      minutes: confident ? 4 : 3,
      action: p === 0 ? '订正再换题' : '反向订正',
      why: confident
        ? '选了“很确定”却答错，优先检查思路。'
        : phases[p] + '没通过，回看这一步的误区。',
    }
  if (p === 0)
    return {
      t,
      p: 1,
      rank: confident ? 2 : 3,
      minutes: confident ? 2 : 3,
      action: '换题验证',
      why: confident ? '第一次答对，换个情境独立试一次。' : '答对但没把握，再检验一次思路。',
    }
  if (wait !== null)
    return {
      t,
      p,
      rank: 0,
      minutes: 0,
      action: '等待复测',
      why: correct ? '换题答对，留出一天再试。' : '完成了反向订正，隔日再检验。',
      waitUntil: wait,
    }
  return null
}
export function schedule(history: History, minutes: number, now: number) {
  const tasks = history
    .map((r, t) => nextTask(r, t, now))
    .filter((x): x is Task => x !== null)
    .sort((a, b) => b.rank - a.rank || a.t - b.t)
  const ready: Task[] = [],
    later: Task[] = [],
    waiting: Task[] = []
  let left = minutes
  for (const task of tasks) {
    if (task.waitUntil) waiting.push(task)
    else if (task.minutes <= left) {
      ready.push(task)
      left -= task.minutes
    } else later.push(task)
  }
  return { ready, later, waiting, left }
}
