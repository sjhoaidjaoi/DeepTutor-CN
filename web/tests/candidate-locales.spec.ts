import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import ts from 'typescript'
import { expect, it } from 'vitest'
import english from '@/locales/en/app.json'
import korean from '@/locales/ko/app.json'

// Include aliases such as text(en, cn), menu arrays and the migration status table
// which the global literal t() audit cannot see.
const areas = [
  'app/(auth)',
  'app/(workspace)/learning/practice',
  'app/(workspace)/learning/new',
  'app/(workspace)/learning/page.tsx',
  'app/(utility)/knowledge-bases',
  'app/(utility)/notebooks',
  'components/notebook',
  'components/learning/practice',
  'components/knowledge',
  'components/space/learning',
  'components/settings/QuickModelSetupWorkspace.tsx',
  'features/settings/sections/DataMigrationSettingsSection.tsx',
  'features/settings/sections/WorkspaceSettingsSection.tsx',
]

function collect(path: string, keys: Set<string>) {
  if (statSync(path).isDirectory()) {
    for (const file of readdirSync(path)) collect(join(path, file), keys)
  } else if (/\.tsx?$/.test(path)) {
    const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest)
    function scan(node: ts.Node) {
      if (ts.isStringLiteral(node) && Object.hasOwn(english, node.text)) keys.add(node.text)
      ts.forEachChild(node, scan)
    }
    scan(source)
  }
}

it.each(areas)('keeps Korean learning and recovery messages in %s', path => {
  const keys = new Set<string>()
  collect(path, keys)
  expect([...keys].filter(k => !korean[k as keyof typeof korean]?.trim())).toEqual([])
})
