// Collects the licences of everything that ends up in the interface, and stops
// the build if one of them is not on the allowed list.
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const server = '../src/blutbild_buddy'
const allowed = new Set(JSON.parse(readFileSync(`${server}/allowed_licences.json`, 'utf8')))
const lock = JSON.parse(readFileSync('package-lock.json', 'utf8'))

const parts = []
const refused = []
for (const [path, entry] of Object.entries(lock.packages)) {
  if (!path || entry.dev || entry.devOptional || !existsSync(path)) continue
  const info = JSON.parse(readFileSync(join(path, 'package.json'), 'utf8'))
  const licence = typeof info.license === 'string' ? info.license : 'unknown'
  const choices = licence.replace(/[()]/g, ' ').split(/\s+OR\s+/)
  const fine = choices.some((one) => one.split(/\s+AND\s+/).every((id) => allowed.has(id.trim())))
  if (!fine) refused.push(`${info.name} ${info.version}: ${licence}`)
  const text = readdirSync(path)
    .filter((name) => /^(licen[cs]e|notice|copying)/i.test(name))
    .map((name) => readFileSync(join(path, name), 'utf8'))
    .join('\n\n')
  parts.push({ name: info.name, version: info.version, licence, text })
}

if (refused.length) {
  console.error('These parts have a licence that is not allowed:\n' + refused.join('\n'))
  process.exit(1)
}
writeFileSync(`${server}/web/licences.json`, JSON.stringify(parts))
console.log(`licences.json: ${parts.length} parts, all allowed`)
