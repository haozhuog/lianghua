// 构建前写 public/version.json：版本号 + git 短 sha + 构建时间（设置页显示）
import { execSync } from 'node:child_process'
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const web = resolve(here, '..')
const pkg = JSON.parse(readFileSync(resolve(web, 'package.json'), 'utf8'))
let sha = null
try {
  sha = execSync('git rev-parse --short HEAD', { cwd: resolve(web, '..'), stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim()
} catch {
  sha = null
}
const info = {
  version: pkg.version,
  sha,
  build_time: new Date().toISOString().replace('T', ' ').slice(0, 19),
}
mkdirSync(resolve(web, 'public'), { recursive: true })
writeFileSync(resolve(web, 'public/version.json'), JSON.stringify(info, null, 2))
console.log('version.json', info)
