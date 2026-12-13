// Layout check: no horizontal page overflow on the synthetic extreme pages at 320, 390, 600, 820, 1100, 1280 and 1920 px.
//
//   OMI_BROWSER_LAUNCHER=/path/to/launcher.mjs node node/tests/browser/overflow.mjs [port]
//
// The launcher module must export launchBrowser(options) returning a Playwright browser. Use your machine's
// vetted launcher (sandboxed, current browser, temporary profile). Without a launcher the check is skipped
// (exit 0). The script starts omi-web on 127.0.0.1 with node/tests/fixtures/web/synthetic-extreme.jsonl, opens
// every model and listing page plus home, browse, search and help, opens the first row download menu by a mouse
// click and then every <details> (row menus included), and fails (exit 1) if any page is wider than the window or a
// row menu does not open. Every request outside the local server is blocked.
import { spawn } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..', '..', '..');
const FIXTURE = join(HERE, '..', 'fixtures', 'web', 'synthetic-extreme.jsonl');
const PORT = Number(process.argv[2] || 18690);
const BASE = `http://127.0.0.1:${PORT}`;
const WIDTHS = [320, 390, 600, 820, 1100, 1280, 1920];
const launcher = process.env.OMI_BROWSER_LAUNCHER ||
  join(process.env.HOME || '', '.config', 'browser-automation', 'safe-chromium.mjs');
if (!existsSync(launcher)) {
  console.log('skipped: no browser launcher (set OMI_BROWSER_LAUNCHER)');
  process.exit(0);
}
const { launchBrowser } = await import(pathToFileURL(launcher).href);

const serve = `
import os, sys, tempfile
sys.path.insert(0, ${JSON.stringify(join(ROOT, 'node', 'lib'))})
import omi_web as W
home = tempfile.mkdtemp(prefix="omi-overflow-")
os.makedirs(os.path.join(home, "state")); os.makedirs(os.path.join(home, "snapshots"))
open(os.path.join(home, "omi.conf"), "w").write("[node]\\nname = overflow-check\\nbind = 127.0.0.1\\nport = 1\\n")
open(os.path.join(home, "deny-ids.txt"), "w").write("# none\\n")
cfg = W.load_config(home, None, {"port": ${PORT}, "access_log": "false",
    "ipfs_gateways": "https://gw.example.org/ipfs/{cid}/{path} https://{cid}.ipfs.sub.example.net/{path}"})
srv, proj = W.build(cfg, W.FileSource(${JSON.stringify(FIXTURE)}))
proj.refresh()
print("ready", flush=True)
srv.serve_forever()
`;
const server = spawn('python3', ['-c', serve], { stdio: ['ignore', 'pipe', 'inherit'] });
await new Promise((resolve, reject) => {
  server.stdout.on('data', d => { if (String(d).includes('ready')) resolve(); });
  server.on('exit', c => reject(new Error('server exited ' + c)));
});

const evs = readFileSync(FIXTURE, 'utf8').trim().split('\n').map(l => JSON.parse(l));
const pages = ['/', '/?get=torrent', '/browse', '/help/download', '/search?q=synthlab', '/search?q=datelab&get=magnet&sort=recent',
  '/search?mech=ipfs'];
const browser = await launchBrowser({ headless: true });
const failures = [];
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.route('**/*', r => r.request().url().startsWith(BASE) ? r.continue() : r.abort('blockedbyclient'));
  const page = await ctx.newPage();
  for (const ev of evs.filter(e => e.kind !== 1985)) {
    pages.push('/listing/' + ev.id);
    await page.goto(BASE + '/listing/' + ev.id);
    const m = await page.locator('a[href^="/model/"]').first().getAttribute('href');
    if (m && !pages.includes(m.split('#')[0])) pages.push(m.split('#')[0]);
  }
  await ctx.close();
  for (const w of WIDTHS) {
    const c = await browser.newContext({ viewport: { width: w, height: 900 } });
    await c.route('**/*', r => r.request().url().startsWith(BASE) ? r.continue() : r.abort('blockedbyclient'));
    const p = await c.newPage();
    for (const path of pages) {
      await p.goto(BASE + path);
      const menu = p.locator('details.getmenu > summary').first();
      if (await menu.count()) {
        await menu.click();
        if (!(await menu.evaluate(s => s.parentElement.open))) failures.push(`${w}px ${path}: a row menu did not open on click`);
      }
      await p.evaluate(() => document.querySelectorAll('details').forEach(d => { d.open = true; }));
      const o = await p.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
      if (o.sw > o.cw) failures.push(`${w}px ${path}: page ${o.sw}px wide in a ${o.cw}px window`);
    }
    await c.close();
  }
} finally {
  await browser.close();
  server.kill();
}
console.log(`checked ${pages.length} pages at ${WIDTHS.join(', ')} px`);
if (failures.length) {
  console.log(failures.join('\n'));
  process.exit(1);
}
console.log('no horizontal overflow');
