// Download interactions in the result rows, in a real browser, against a running local node.
//
//   cd ~/.config/browser-automation && node /path/to/node/tests/browser/interact.mjs http://127.0.0.1:PORT [SHOT_DIR]
//
// Start the node first (node/tests/browser/disposable_node.py serves the seed catalog plus the synthetic data).
// The launcher module (OMI_BROWSER_LAUNCHER, default ~/.config/browser-automation/safe-chromium.mjs) must export
// launchBrowser(options). Nothing outside the local node is fetched: every other request is recorded and answered
// locally with 204 No Content, so a gateway link is followed but never downloaded and the page stays where it is.
// External protocols (magnet:, ipfs://) are confirmed through the DevTools protocol (Page.frameRequestedNavigation).
// Checks:
//   1. a direct magnet link in a row asks to open magnet: and the page stays put;
//   2. a direct IPFS link goes to the first configured HTTPS gateway (recorded, not fetched);
//   3. a row menu opens by mouse and by keyboard (Enter, Space, Escape), and an option in it can be picked;
//   4. in a warned menu the warning is visible and comes before every link;
//   5. the model name still opens the model page; sizes are in the link text; a magnet click shows a "Nothing
//      happened?" line in its row; the Get header links to the help; a click outside an open menu only closes it;
//      a result set without dates has no Published column;
//   6. at 1280, 820, 390 and 320 px a menu opens by mouse and nothing overflows sideways, with one or every menu
//      open; screenshots go to SHOT_DIR.
// Prints one JSON report; exit 1 when a check fails.
import { existsSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const BASE = (process.argv[2] || '').replace(/\/$/, '');
const SHOTS = process.argv[3] || '';
if (!BASE.startsWith('http://127.0.0.1:')) {
  console.error('usage: interact.mjs http://127.0.0.1:PORT [SHOT_DIR]');
  process.exit(2);
}
const launcher = process.env.OMI_BROWSER_LAUNCHER ||
  join(process.env.HOME || '', '.config', 'browser-automation', 'safe-chromium.mjs');
if (!existsSync(launcher)) {
  console.log('skipped: no browser launcher (set OMI_BROWSER_LAUNCHER)');
  process.exit(0);
}
const { launchBrowser } = await import(pathToFileURL(launcher).href);
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

const report = { checks: [], intercepted: [], external: [], screenshots: [] };
const failures = [];
function check(name, ok, detail = '') {
  report.checks.push({ name, ok: !!ok, detail });
  if (!ok) failures.push(`${name}: ${detail}`);
}

const browser = await launchBrowser({ headless: true });
async function context(width, height = 900) {
  const ctx = await browser.newContext({ viewport: { width, height } });
  await ctx.route('**/*', r => {
    const url = r.request().url();
    if (url.startsWith(BASE)) return r.continue();
    report.intercepted.push(url);
    return r.fulfill({ status: 204, body: '' });  // followed, never fetched; a 204 keeps the current page
  });
  const page = await ctx.newPage();
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Page.enable');
  const external = [];
  cdp.on('Page.frameRequestedNavigation', e => {
    if (!/^https?:/.test(e.url)) { external.push(e.url); report.external.push(e.url); }
  });
  return { ctx, page, external };
}
const settle = p => p.waitForTimeout(400);

try {
  let { ctx, page, external } = await context(1280);

  // 1. direct magnet link in a row
  await page.goto(BASE + '/');
  const magnet = page.locator('td.getvia > a.get[href^="magnet:"]').first();
  check('a row has a direct magnet link', await magnet.count() === 1);
  const mhref = await magnet.getAttribute('href');
  check('direct magnet link is canonical with a display name', /^magnet:\?xt=urn:bt[im]h:[^&]+(&xt=urn:btmh:[^&]+)?&dn=[^&]+$/.test(mhref) &&
    !mhref.includes('tr='), mhref);
  let before = page.url();
  await magnet.click({ noWaitAfter: true });
  await settle(page);
  check('clicking it asks the browser to open magnet:', external.some(u => u === mhref), JSON.stringify(external));
  check('the page stays put after the magnet click', page.url() === before, page.url());
  check('the direct link shows its size', /^Magnet \d/.test((await magnet.innerText()).trim()), await magnet.innerText());
  const hint = page.locator('tr', { has: magnet }).locator('.maghint');
  check('after the magnet click the row says what to do if nothing happened', await hint.isVisible() &&
    (await hint.innerText()).startsWith('Nothing happened? You need a BitTorrent app') &&
    await hint.locator('a').getAttribute('href') === '/help/download#magnet', await hint.count() ? await hint.innerText() : 'none');
  check('the Get column header links to the download help',
    await page.locator('th.getvia a').getAttribute('href') === '/help/download');

  await ctx.close();

  // 2. direct IPFS link: first configured gateway, intercepted, never fetched (a fresh page: the external protocol
  // request above may leave a pending prompt in the old one)
  ({ ctx, page, external } = await context(1280));
  await page.goto(BASE + '/');
  const ipfs = page.locator('td.getvia > a.get[href^="https://"][title*="IPFS gateway"]').first();
  check('a row has a direct IPFS gateway link', await ipfs.count() === 1);
  const ihref = await ipfs.getAttribute('href');
  before = page.url();
  const n0 = report.intercepted.length;
  await ipfs.click({ noWaitAfter: true });
  await settle(page);
  check('clicking it requests that gateway URL (intercepted, 204)', report.intercepted.slice(n0).includes(ihref), ihref);
  check('the page stays put after the IPFS click', page.url() === before, page.url());
  check('the direct IPFS link uses the first configured gateway', ihref.startsWith('https://ipfs.orbitor.dev/ipfs/'), ihref);
  check('a direct IPFS link is a single file, never a .tar', !ihref.includes('format=tar'), ihref);
  check('the direct IPFS link shows its size', /^IPFS \d/.test((await ipfs.innerText()).trim()), await ipfs.innerText());
  report.direct_ipfs = ihref;

  await ctx.close();

  // 3a. a menu by mouse: open, close by a click elsewhere, open again, pick an option (an IPFS menu, so the pick is
  // an HTTPS gateway URL that the route records)
  ({ ctx, page, external } = await context(1280));
  await page.goto(BASE + '/');
  const menu = page.locator('details.getmenu:not(.split)', { has: page.locator('.menuopts a.get[href^="https://"]') }).first();
  check('a row has a menu with HTTPS options', await menu.count() === 1);
  await menu.locator('summary').click();
  check('the menu opens on click', await menu.evaluate(d => d.open));
  check('its panel is visible', await menu.locator('.menupanel').isVisible());
  // a click elsewhere only closes it: here a click on another row's model name must not open that page
  const other = page.locator('td.modelname a').first();
  const at = page.url();
  await other.click({ noWaitAfter: true });
  await settle(page);
  check('a click elsewhere closes the menu', !(await menu.evaluate(d => d.open)));
  check('that click does not activate what is underneath', page.url() === at, page.url());
  await menu.locator('summary').click();
  const opt = menu.locator('.menuopts a.get[href^="https://"]').nth(1);
  const ohref = await opt.getAttribute('href');
  before = page.url();
  const i0 = report.intercepted.length;
  await opt.click({ noWaitAfter: true });
  await settle(page);
  check('picking an option in the menu follows that link (intercepted, 204)', report.intercepted.slice(i0).includes(ohref), ohref);
  check('the page stays put after picking an option', page.url() === before, page.url());
  report.menu_pick = ohref;
  await ctx.close();

  // 3b. by keyboard: Enter opens, Escape closes, Space opens, Tab reaches the first option, Enter follows it
  ({ ctx, page, external } = await context(1280));
  await page.goto(BASE + '/');
  const kmenu = page.locator('details.getmenu:not(.split)').first();
  const summary = kmenu.locator('summary');
  await summary.focus();
  await page.keyboard.press('Enter');
  check('Enter opens the menu', await kmenu.evaluate(d => d.open));
  await page.keyboard.press('Escape');
  check('Escape closes the menu', !(await kmenu.evaluate(d => d.open)));
  check('focus returns to the menu button', await summary.evaluate(s => document.activeElement === s));
  await page.keyboard.press(' ');
  check('Space opens the menu', await kmenu.evaluate(d => d.open));
  let reached = false;
  for (let k = 0; k < 6 && !reached; k++) {
    await page.keyboard.press('Tab');
    reached = await page.evaluate(() => document.activeElement && document.activeElement.matches('.menuopts a.get'));
  }
  check('Tab reaches an option link inside the open menu', reached);
  const khref = await page.evaluate(() => document.activeElement.getAttribute('href'));
  const e1 = external.length, i1 = report.intercepted.length;
  await page.keyboard.press('Enter');
  await settle(page);
  check('Enter on the option follows it', external.slice(e1).includes(khref) || report.intercepted.slice(i1).includes(khref), khref);
  report.keyboard_pick = khref;

  await ctx.close();

  // 4. warned menu: the warning is visible before any link
  ({ ctx, page, external } = await context(1280));
  await page.goto(BASE + '/browse?page_size=50');
  const warned = page.locator('details.getmenu', { has: page.locator('.optwarn') }).first();
  check('a warned option is in a row menu', await warned.count() === 1);
  const row = page.locator('tr', { has: warned });
  const label = (await warned.locator('summary').innerText()).split('\n')[0].replace(/[^A-Za-z ]+$/, '').trim();
  const direct = await row.locator('td.getvia > a.get').evaluateAll(as => as.map(a => a.textContent));
  check('a warned row has no direct link for that method', !direct.some(t => t.startsWith(label)), JSON.stringify({ label, direct }));
  await warned.locator('summary').click();
  const order = await warned.evaluate(d => {
    const w = d.querySelector('.menuwarn');
    const first = d.querySelector('.menupanel a');
    const optwarn = d.querySelector('.optwarn');
    const li = optwarn && optwarn.closest('li');
    return {
      warnBeforeLinks: !!(w.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING),
      optwarnBeforeItsLink: !!(li && optwarn.compareDocumentPosition(li.querySelector('a')) & Node.DOCUMENT_POSITION_FOLLOWING),
      warnTop: w.getBoundingClientRect().top, linkTop: first.getBoundingClientRect().top,
    };
  });
  check('the warning comes before every link in the menu', order.warnBeforeLinks && order.warnTop < order.linkTop, JSON.stringify(order));
  check('the option warning comes before that option\'s link', order.optwarnBeforeItsLink);
  check('the warning is visible', await warned.locator('.menuwarn').isVisible());
  if (SHOTS) {
    const f = join(SHOTS, 'warned-menu-1280.png');
    await page.screenshot({ path: f });
    report.screenshots.push(f);
  }

  // 4b. a result set with no known date has no Published column
  await page.goto(BASE + '/search?q=date-malformed');
  check('no Published column when every date is unknown', await page.locator('th.pubdate').count() === 0 &&
    await page.locator('table.results.nodates').count() === 1);
  await ctx.close();

  // 5. the model name opens the model page
  ({ ctx, page, external } = await context(1280));
  await page.goto(BASE + '/');
  const name = page.locator('td.modelname a').first();
  const href = await name.getAttribute('href');
  await name.click();
  await page.waitForLoadState('domcontentloaded');
  check('the model name opens the model page', page.url() === BASE + href && href.startsWith('/model/'), page.url());
  await ctx.close();

  // 6. widths: one menu opened by mouse (screenshot), then several open at once; never horizontal overflow
  for (const w of [1280, 820, 390, 320]) {
    const c = await context(w, 1000);
    for (const [path, tag] of [['/', 'home'], ['/search?q=synthlab', 'synthetic']]) {
      await c.page.goto(BASE + path);
      if (SHOTS && tag === 'home') {
        const f = join(SHOTS, `home-${w}.png`);
        await c.page.screenshot({ path: f });
        report.screenshots.push(f);
      }
      const sums = c.page.locator('details.getmenu:not(.split) > summary');
      if (await sums.count()) {
        await sums.first().scrollIntoViewIfNeeded();
        await sums.first().click();
        check(`${w}px ${path}: a menu opens by mouse`, await sums.first().evaluate(s => s.parentElement.open));
        const o = await c.page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
        check(`${w}px ${path}: no horizontal overflow with one menu open`, o.sw <= o.cw, JSON.stringify(o));
        if (SHOTS) {
          const f = join(SHOTS, `${tag}-menu-${w}.png`);
          await c.page.screenshot({ path: f });
          report.screenshots.push(f);
        }
      }
      await c.page.evaluate(() => document.querySelectorAll('details.getmenu').forEach(d => { d.open = true; }));
      const o = await c.page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
      check(`${w}px ${path}: no horizontal overflow with every menu open`, o.sw <= o.cw, JSON.stringify(o));
    }
    await c.ctx.close();
  }
} catch (e) {
  failures.push('error: ' + String(e && e.message || e).split('\n')[0]);
} finally {
  await browser.close();
}
report.intercepted = [...new Set(report.intercepted)];
report.external = [...new Set(report.external)];
report.failures = failures;
console.log(JSON.stringify(report, null, 1));
process.exit(failures.length ? 1 : 0);
