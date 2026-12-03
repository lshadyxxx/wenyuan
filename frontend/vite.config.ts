import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { cpSync, existsSync, readFileSync } from 'node:fs'
import { resolve, sep } from 'node:path'
const pdfRoot = resolve('node_modules/pdfjs-dist')
function pdfAssets() {
  return {
    name: 'local-pdf-assets',
    configureServer(server: import('vite').ViteDevServer) {
      server.middlewares.use('/pdfjs', (req, res, next) => {
        const path = (req.url || '').split('?')[0]!
        if (!/^\/(cmaps|standard_fonts|wasm)\/[a-zA-Z0-9_.-]+$/.test(path)) return next()
        const file = resolve(pdfRoot, '.' + path)
        if (!file.startsWith(pdfRoot + sep) || !existsSync(file)) return next()
        res.setHeader('Content-Type', file.endsWith('.wasm') ? 'application/wasm' : 'application/octet-stream')
        res.end(readFileSync(file))
      })
    },
    writeBundle(options: { dir?: string }) {
      for (const name of ['cmaps', 'standard_fonts', 'wasm']) cpSync(resolve(pdfRoot, name), resolve(options.dir || 'dist', 'pdfjs', name), { recursive: true })
    },
  }
}
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, resolve('..'), '')
  const frontendPort = Number(env.FRONTEND_PORT || 5175)
  const apiPort = Number(env.API_PORT || 8001)
  return {
    plugins: [vue(), pdfAssets()],
    server: {
      port: frontendPort,
      strictPort: true,
      proxy: { '/api': { target: 'http://127.0.0.1:' + apiPort, changeOrigin: true } },
    },
  }
})
