// Render a local HTML file to A4 PDF with headless Microsoft Edge via CDP.
// Usage: node print_pdf.js <htmlPath> <outPdf> [footerLabel]
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');

const htmlPath = path.resolve(process.argv[2]);
const outPath = path.resolve(process.argv[3]);
const footerLabel = process.argv[4] || 'Document';
const edgeCandidates = [
  process.env.EDGE_PATH,
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
].filter(Boolean);
const edge = edgeCandidates.find((p) => fs.existsSync(p));

const A4 = { w: 210 / 25.4, h: 297 / 25.4 };
const MM = 1 / 25.4;

function esc(text) {
  return String(text).replace(/[&<>"]/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
  })[ch]);
}

function footerTemplate() {
  const label = esc(footerLabel);
  return `
  <div style="width:100%;font-family:'Microsoft YaHei','Segoe UI',sans-serif;color:#8E887E;font-size:7.4pt;padding:0 20mm;box-sizing:border-box;">
    <div style="border-top:0.6px solid #DDD7CB;padding-top:5px;display:flex;justify-content:space-between;align-items:baseline;">
      <span style="letter-spacing:0.04em;">${label}</span>
      <span>第 <span class="pageNumber"></span> 页 / 共 <span class="totalPages"></span> 页</span>
    </div>
  </div>`;
}

async function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

(async () => {
  if (!edge) throw new Error('未找到 Microsoft Edge；可通过 EDGE_PATH 指定可执行文件');
  const port = 9300 + Math.floor(Math.random() * 400);
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), 'docpipe-edge-'));
  const proc = spawn(edge, [
    '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run',
    '--no-default-browser-check', '--disable-extensions', '--disable-background-networking',
    '--disable-sync', '--disable-component-update', '--metrics-recording-only',
    '--allow-file-access-from-files',
    `--remote-debugging-port=${port}`, `--user-data-dir=${userDir}`, 'about:blank'
  ], { stdio: 'ignore', windowsHide: true });

  let version = null;
  for (let i = 0; i < 120; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (r.ok) { version = await r.json(); break; }
    } catch (_) {}
    await sleep(250);
  }
  if (!version) throw new Error('Edge DevTools endpoint did not start');

  const ws = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = () => reject(new Error('WebSocket connection failed'));
  });

  let nextId = 1;
  const pending = new Map();
  const waiters = [];
  let sessionId = null;
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id) {
      const p = pending.get(msg.id);
      if (p) {
        pending.delete(msg.id);
        if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
        else p.resolve(msg.result);
      }
      return;
    }
    if (msg.method === 'Page.loadEventFired') {
      for (const w of waiters.splice(0)) w();
    }
  };
  function send(method, params = {}, sess) {
    const id = nextId++;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      const payload = { id, method, params };
      if (sess) payload.sessionId = sess;
      ws.send(JSON.stringify(payload));
    });
  }

  try {
    const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
    const attach = await send('Target.attachToTarget', { targetId, flatten: true });
    sessionId = attach.sessionId;
    await send('Page.enable', {}, sessionId);
    await send('Runtime.enable', {}, sessionId);

    const loadPromise = new Promise((resolve, reject) => {
      waiters.push(resolve);
      setTimeout(() => reject(new Error('Page load timeout')), 30000);
    });
    const fileUrl = 'file:///' + htmlPath.replace(/\\/g, '/').split('/').map((s, i) => i === 0 ? s : encodeURIComponent(s)).join('/');
    await send('Page.navigate', { url: fileUrl }, sessionId);
    await loadPromise;

    await send('Runtime.evaluate', {
      expression: `(async () => { await document.fonts.ready; await new Promise(r => setTimeout(r, 400)); return document.body.scrollHeight; })()`,
      awaitPromise: true, returnByValue: true
    }, sessionId);

    const result = await send('Page.printToPDF', {
      displayHeaderFooter: true,
      printBackground: true,
      preferCSSPageSize: false,
      paperWidth: A4.w,
      paperHeight: A4.h,
      scale: 1,
      headerTemplate: '<div style="display:none"></div>',
      footerTemplate: footerTemplate(),
      marginTop: 22 * MM,
      marginBottom: 18 * MM,
      marginLeft: 20 * MM,
      marginRight: 20 * MM,
      generateDocumentOutline: true,
      generateTaggedPDF: true
    }, sessionId);
    fs.writeFileSync(outPath, Buffer.from(result.data, 'base64'));
    console.log(`PDF written: ${outPath} (${fs.statSync(outPath).size} bytes)`);
  } finally {
    try { ws.close(); } catch (_) {}
    try { proc.kill(); } catch (_) {}
    await sleep(300);
    try { fs.rmSync(userDir, { recursive: true, force: true }); } catch (_) {}
  }
})().catch((err) => {
  console.error(err.stack || err);
  process.exit(1);
});
