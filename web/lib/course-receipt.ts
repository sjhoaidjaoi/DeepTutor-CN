// Process memory only. A different submission or workspace invalidates the binding.
let pending: { workspace: string; draft: string; token: string; until: number } | undefined
let timer: ReturnType<typeof setTimeout> | undefined

function clear() {
  clearTimeout(timer)
  pending = undefined
  window.removeEventListener('deeptutor:before-workspace-switch', clear)
}

export function armReceipt(workspace: string, draft: string, token?: string) {
  clear()
  if (!token) return
  pending = { workspace, draft: draft.trim(), token, until: Date.now() + 600000 }
  timer = setTimeout(clear, 600000)
  window.addEventListener('deeptutor:before-workspace-switch', clear)
}

export function takeReceipt(workspace: string, draft: string) {
  if (!pending) return undefined
  const row = pending
  clear()
  if (row.workspace === workspace && row.draft === draft.trim() && row.until > Date.now())
    return row.token
}
