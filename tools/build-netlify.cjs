const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname,'..');
const target = path.join(root,'dist');
const backend = process.env.STILL_API_ORIGIN;
if (!backend) throw new Error('Set STILL_API_ORIGIN in Netlify to your persistent Python backend URL (for example https://your-service.onrender.com). See docs/DEPLOYMENT.md.');
const url = new URL(backend);
if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error('STILL_API_ORIGIN must be a plain HTTPS origin with no path, credentials, or query.');
fs.mkdirSync(target,{recursive:true});
// Only public app assets go to Netlify, never databases, uploads, or server code.
const files = ['index.html','style.css','script.js','sw.js','manifest.webmanifest','icon.svg','admin.html','admin.js'];
for (const file of files) fs.copyFileSync(path.join(root,'public',file),path.join(target,file));
fs.writeFileSync(path.join(target,'_redirects'),`/api/* ${url.origin}/api/:splat 200!\n`);
console.log('Netlify build ready: 8 public assets and same-origin API proxy.');
