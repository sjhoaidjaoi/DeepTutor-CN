import { expect, it } from 'vitest'
import { armReceipt, takeReceipt } from '@/lib/course-receipt'
import { buildStartTurnInput } from '@/features/chat/controllers/buildStartTurnInput'

const receipt = 'a'.repeat(32) + '.solve'
it('binds only an approved draft once to a typed native request', () => {
  armReceipt('w', '导数', receipt)
  const token = takeReceipt('w', '导数')
  expect(token).toEqual(receipt)
  expect(buildStartTurnInput({ content: '导数', courseReceipt: token }).course_receipt).toBe(receipt)
  expect(takeReceipt('w', '导数')).toBeUndefined()
})

it('does not file edited drafts or drafts from another workspace', () => {
  armReceipt('w', '导数', receipt)
  expect(takeReceipt('w', '其他问题')).toBeUndefined()
  armReceipt('w', '导数', receipt)
  expect(takeReceipt('x', '导数')).toBeUndefined()
  expect(takeReceipt('w', '导数')).toBeUndefined()
})
