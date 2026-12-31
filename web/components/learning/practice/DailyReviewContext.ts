import { createContext, type ReactNode } from 'react'
import type { useDailyReview } from './useDailyReview'

export type DailyReview = ReturnType<typeof useDailyReview>
export const ReviewSurface = createContext<'page' | 'panel' | 'locked'>('page')
export const DailyReviewContext = createContext<
  | (DailyReview & {
      sessionView: ReactNode
      closeSession: () => void
      saving: boolean
    })
  | null
>(null)
