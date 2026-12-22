// PoC parte 2: URL estable + cookie renovable. Corte, vencimiento, reanudación.
const puppeteer = require('puppeteer-core');
const fs = require('fs'), path = require('path'), { spawn, execSync } = require('child_process');
const [outDir, locFile, cutAtStr, expireWaitStr] = process.argv.slice(2);
const loc = JSON.parse(fs.readFileSync(locFile, 'utf8')).locator;
const cutAt = Number(cutAtStr), expireWait = Number(expireWaitStr);
const PORT = '8902', CUT = '/tmp/t177-cut-poc'; try { fs.unlinkSync(CUT); } catch {}
fs.mkdirSync(outDir, { recursive: true });
const dlDir = path.join(outDir, 'downloads'); fs.mkdirSync(dlDir, { recursive: true });
const events = path.join(outDir, 'events.jsonl');
const log = (o) => { o.t = new Date().toISOString(); fs.appendFileSync(events, JSON.stringify(o) + '\n'); console.log(JSON.stringify(o)); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
let proxy;
(async () => {
  proxy = spawn('python3', [path.join(__dirname, 'proxy.py'), PORT, process.env.RATE_MB || '25', CUT, path.join(outDir, 'proxy.jsonl')], { stdio: 'inherit' });
  await sleep(800);
  const browser = await puppeteer.launch({
    executablePath: '/usr/bin/google-chrome', headless: true,
    args: [`--proxy-server=http://127.0.0.1:${PORT}`, '--proxy-bypass-list=<-loopback>', '--no-first-run', '--no-sandbox',
      `--log-net-log=${path.join(outDir, 'netlog.raw.json')}`, `--user-data-dir=${path.join(outDir, 'profile')}`],
  });
  const cdp = await browser.target().createCDPSession();
  await cdp.send('Browser.setDownloadBehavior', { behavior: 'allowAndName', downloadPath: dlDir, eventsEnabled: true });
  let last = {};
  cdp.on('Browser.downloadWillBegin', e => log({ ev: 'willBegin', file: e.suggestedFilename }));
  cdp.on('Browser.downloadProgress', e => { if (last.state !== e.state) log({ ev: 'cdpState', state: e.state, received: e.receivedBytes }); last = e; });
  const portal = await browser.newPage();
  await portal.goto(`http://umg.genly.test:8788/index.html?loc=${loc}`);
  await portal.waitForFunction(() => document.getElementById('auth').textContent.startsWith('auth ok'), { timeout: 20000 });
  log({ ev: 'portalAuth', text: await portal.$eval('#auth', e => e.textContent) });
  await portal.screenshot({ path: path.join(outDir, '0-portal.png') });
  await portal.click('#dl');
  while (!(last.receivedBytes >= cutAt)) await sleep(200);
  log({ ev: 'CUT', receivedAtCut: last.receivedBytes });
  fs.writeFileSync(CUT, '1');
  const dl = await browser.newPage();
  await dl.goto('chrome://downloads'); await sleep(1500);
  const item = () => dl.evaluate(() => {
    const it = document.querySelector('downloads-manager').shadowRoot.querySelector('downloads-item');
    const d = it.data;
    return { state: d.state, resume: d.resume, retry: d.retry, lastReason: d.lastReasonText, progress: d.progressStatusText, percent: d.percent };
  });
  const click = (re) => dl.evaluate((src) => {
    const sr = document.querySelector('downloads-manager').shadowRoot.querySelector('downloads-item').shadowRoot;
    const b = [...sr.querySelectorAll('cr-button, button')].find(x => new RegExp(src, 'i').test(x.innerText.trim()));
    if (b) { b.click(); return b.id + ':' + b.innerText.trim(); } return null;
  }, re);
  log({ ev: 'afterCut', ...(await item()) });
  await dl.screenshot({ path: path.join(outDir, '1-cortada.png') });
  log({ ev: 'waitingForAuthExpiry', sec: expireWait });
  await sleep(expireWait * 1000);
  fs.unlinkSync(CUT); log({ ev: 'NETWORK_RESTORED' });
  // A) Reanudar con la autorización vencida (sin volver al portal).
  log({ ev: 'resumeWithExpiredAuth', clicked: await click('^(resume|reanudar)$') });
  for (let i = 0; i < 20; i++) { await sleep(1000); const s2 = await item(); if (i > 4 && s2.state !== 0) break; }
  log({ ev: 'afterExpiredResume', ...(await item()) });
  await dl.screenshot({ path: path.join(outDir, '2-vencida.png') });
  // B) El portal renueva la autorización (misma URL) y se reanuda.
  await portal.bringToFront();
  const ok = await portal.evaluate(() => window.renew());
  log({ ev: 'portalRenewed', ok, text: await portal.$eval('#auth', e => e.textContent) });
  await dl.bringToFront();
  log({ ev: 'resumeAfterRenew', clicked: await click('^(resume|reanudar)$') || await click('^(retry|reintentar)$') });
  let st;
  for (let i = 0; i < 600; i++) { await sleep(2000); st = await item(); if (st.state === 2 || (st.state === 5 && i > 5)) break; }
  log({ ev: 'final', ...st });
  await dl.screenshot({ path: path.join(outDir, '3-final.png') });
  await browser.close();
})().catch(e => log({ ev: 'error', msg: String(e) })).finally(() => { try { proxy.kill(); } catch {} });
