export type PaperDimension = {
  page: number | null
  quote: string
}

export type PaperMetric = {
  name: string
  value: string
  page: number
  quote: string
}

export type PaperPage = {
  page: number
  text: string
}

export type ResearchPaper = {
  id: string
  filename: string
  title: string
  authors: string[]
  year: string
  venue: string
  doi: string
  pageCount: number
  pages: PaperPage[]
  problem: PaperDimension
  method: PaperDimension
  experiment: PaperDimension
  limitations: PaperDimension
  metrics: PaperMetric[]
  keywords: string[]
  bibtex: string
  gbt7714: string
  addedAt: number
}

export type CompareResult = {
  columns: { id: string; title: string; year: string; venue: string }[]
  rows: { dimension: string; cells: string[] }[]
  commonKeywords: string[]
  highlights: string[]
  markdown: string
}

export type VerifyItem = {
  claim: string
  status: 'verified' | 'mismatch' | 'unverified'
  note: string
  evidence: { paper: string; page: number; quote: string } | null
  citationIssues: string[]
  dimensionIssues: string[]
}

export type VerifyResult = {
  summary: {
    total: number
    verified: number
    mismatch: number
    unverified: number
    citation_issues: number
    dimension_issues: number
  }
  items: VerifyItem[]
}

export type ResearchState = {
  papers: ResearchPaper[]
  lastCompare?: CompareResult
  lastDraft?: string
}

export const initialResearch: ResearchState = {
  papers: [],
  lastDraft: '',
}
