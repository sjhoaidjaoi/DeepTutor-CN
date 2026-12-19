import { readFileSync } from 'node:fs'
import { it, expect } from 'vitest'
import { APP_LANGUAGES } from '@/i18n/languages'
import { ensureLanguage, initI18n } from '@/i18n/init'
import en from '@/locales/en/app.json'

const courseKeys = Object.keys(en).filter(key => /^(study|cnStudy|c1|c2)\./.test(key))

it('loads the selected course language at runtime even after switching from Simplified Chinese', async () => {
  const i18n = initI18n('en')
  for (const { code } of APP_LANGUAGES) {
    await ensureLanguage(code)
    await i18n.changeLanguage(code)
    const messages = JSON.parse(readFileSync('locales/' + code + '/app.json', 'utf8'))
    expect(i18n.t('study.library'), code).toBe(messages['study.library'])
    expect(i18n.t('c2.title'), code).toBe(messages['c2.title'])
  }
})

it.each(APP_LANGUAGES)('keeps course, evidence and timer messages in $code', ({ code }) => {
  const messages: Record<string, string> = JSON.parse(
    readFileSync('locales/' + code + '/app.json', 'utf8')
  )
  const missing = courseKeys.filter(key => !messages[key]?.trim() || messages[key] === key)
  expect(missing).toEqual([])
  for (const key of courseKeys) {
    const tokens = (value: string) =>
      value.match(/\{\{[^}]+\}\}|\b(?:lo|hi|mid|EMPTY)\b/g)?.sort() ?? []
    const original = en[key as keyof typeof en]
    for (const token of new Set(tokens(original))) {
      expect(messages[key], key).toContain(token)
    }
  }
})
