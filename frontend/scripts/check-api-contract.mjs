import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'

// Git on Windows may check generated text out with CRLF. Hash canonical LF.
const document = readFileSync(new URL('../../contracts/openapi.json', import.meta.url), 'utf8').replace(/\r\n/g, '\n')
const generated = readFileSync(new URL('../src/api/generated.ts', import.meta.url), 'utf8').replace(/\r\n/g, '\n')
const digest = createHash('sha256').update(document).digest('hex')
if (!generated.includes(`// schema-sha256: ${digest}\n`)) {
  throw new Error('API contract changed. Run backend/scripts/export_contract.py before building.')
}
