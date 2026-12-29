import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig, type ProxyOptions, type Plugin } from 'vite'

const noEditorEndpoint:Plugin={
  name:'disable-remote-editor-launch',
  configureServer(server){
    // A LAN-facing development server must not launch desktop editor commands for clients.
    server.middlewares.use((request,response,next)=>{
      if(request.url?.split('?')[0]==='/__open-in-editor'){
        response.statusCode=404;response.end();return
      }
      next()
    })
  },
}

const proxySecurity:ProxyOptions['configure']=(proxy)=>{
  proxy.on('proxyReq',(outgoing,incoming)=>{
    // The loopback API trusts this proxy; untrusted clients cannot choose their IP/host.
    const peer=incoming.socket.remoteAddress||'127.0.0.1'
    outgoing.setHeader('X-Forwarded-For',peer)
    outgoing.setHeader('X-Forwarded-Proto', 'http')
    outgoing.removeHeader('Forwarded')
    outgoing.removeHeader('X-Forwarded-Host')
  })
}
const securityHeaders={
  'X-Content-Type-Options':'nosniff',
  'X-Frame-Options':'DENY',
  'Referrer-Policy':'no-referrer',
  'Content-Security-Policy':"object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
}

// One public entry serves HTTP, authenticated images and long-lived SSE.
// The API/database stay on loopback; LAN clients only need port 5173.
const proxy = {
  '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true, timeout: 0, proxyTimeout: 0, configure:proxySecurity },
  '/_AMapService': { target: 'http://127.0.0.1:8000', changeOrigin: true, configure:proxySecurity },
}

export default defineConfig({
  plugins: [noEditorEndpoint,vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    headers:securityHeaders,
    fs:{strict:true,allow:[fileURLToPath(new URL('.',import.meta.url))],deny:['.env','.env.*','*.{crt,pem,key}','**/.git/**','**/private/**','**/backups/**']},
    proxy,
  },
  preview: { host: '0.0.0.0', port: 5173, strictPort: true, headers:securityHeaders, proxy },
})
