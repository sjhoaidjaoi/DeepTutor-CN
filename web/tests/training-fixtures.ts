export const prefs = {
  minutes: 15,
  goal: 'stack',
  citation_id: '',
  deadline_ms: null,
  focus: [],
  locked: [],
  exclude: [],
}
export const execution = {
  revision: 'a',
  state: 'ready',
  completed: [],
  skipped: [],
  blocked: [],
  startable: ['pop'],
  remaining_ms: 900000,
  spent_ms: 0,
  deadline_ms: null,
  total: 15,
}
export const initial = {
  prefs,
  saved: ['pop'],
  plan: ['pop'],
  preview_id: 'x',
  budget: 15,
  status: { pop: 'unseen' },
  minutes: { pop: 3 },
  goals: { pop: 'stack' },
  blocked: [],
  feasible: true,
  history: [],
  execution,
}
export const active = {
  id: 'id',
  role: 'lesson',
  reason: 'no_anchor',
  condition: 'pop',
  item: { ops: 'pop()' },
}
export const running = {
  ...initial,
  active,
  execution: { ...execution, state: 'running', condition: 'pop', revision: 'b', window_ms: 900000 },
}
export const paused = {
  ...initial,
  active: { id: 'id', condition: 'pop' },
  execution: {
    ...running.execution,
    state: 'paused',
    revision: 'c',
    remaining_ms: 870000,
    spent_ms: 30000,
  },
}
