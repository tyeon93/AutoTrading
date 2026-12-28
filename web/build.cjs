const fs=require('node:fs'),path=require('node:path')
const root=path.resolve(process.env.BUILD_ROOT||'.')
const esbuild=require(path.join(root,'node_modules/esbuild'))
const js=esbuild.buildSync({entryPoints:['web/app.tsx'],nodePaths:[path.join(root,'node_modules')],bundle:true,minify:true,write:false,jsx:'automatic',legalComments:'external',define:{'process.env.NODE_ENV':'"production"'},outfile:'bundle.js'}).outputFiles
const css=fs.readFileSync('web/style.css','utf8')
fs.writeFileSync('관리센터.html',`<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"><title>주식 연구실 · 관리 센터</title><style>${css}</style><div id="root"></div><script>${js.find(x=>x.path.endsWith('.js')).text.replaceAll('</script','<\\/script')}</script></html>`)
fs.writeFileSync('web/NOTICE.txt', ['react','react-dom','scheduler','lucide-react'].map(n=>n+'\n'+fs.readFileSync(path.join(root,'node_modules',n,n==='lucide-react'?'LICENSE':'LICENSE'),'utf8')).join('\n'))
