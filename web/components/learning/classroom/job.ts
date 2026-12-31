export const labels = {
  starting: '正在提交',
  queued: '等待生成',
  running: '生成中',
  succeeded: '已生成',
  failed: '生成失败，请检查模型和课堂服务',
  unknown: '提交未确认，请先检查服务再决定是否重建',
}
export type Job = {
  topic: string
  request: string
  status: keyof typeof labels
  progress: number
  stage: string | null
  created: number
  opened_ms?: number | null
  book: string
  page: number
}
