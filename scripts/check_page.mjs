// Browser check for docs/index.html.
//
//   node scripts/check_page.mjs [/path/to/playwright-core]
//
// Launches its own Chromium rather than borrowing a shared Playwright instance, because a
// concurrent process navigating that instance would leave this script measuring some other
// project's page. Every evaluation re-asserts document.title first, so a stolen tab is
// caught rather than quietly measured. The server binds to port 0 so it cannot land on a
// port something else already holds, and the first check reads the bytes served rather
// than trusting a status code.
//
// The point of section 2 is that a page's whole inline script can fail to parse while
// every unit test passes. #totals starts as an ellipsis and only the script can replace
// it, so a syntax error anywhere in that script fails this check.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { existsSync, readdirSync } from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const DOCS = path.join(ROOT, "docs");
const TITLE = "claim-to-source: does the study actually say that?";

// --- find playwright-core without hardcoding a sibling project ---------------
function findPlaywright() {
  const candidates = [];
  if (process.argv[2]) candidates.push(process.argv[2]);
  if (process.env.CTS_PLAYWRIGHT) candidates.push(process.env.CTS_PLAYWRIGHT);
  const roots = [];
  const globalRoot = process.env.NPM_CONFIG_PREFIX
    ? path.join(process.env.NPM_CONFIG_PREFIX, "lib", "node_modules")
    : null;
  if (globalRoot) roots.push(globalRoot);
  const execDir = path.dirname(process.execPath);
  roots.push(path.resolve(execDir, "..", "lib", "node_modules"));
  roots.push("/usr/lib/node_modules", "/usr/local/lib/node_modules");
  for (const root of roots) {
    if (!existsSync(root)) continue;
    candidates.push(path.join(root, "playwright-core"));
    for (const pkg of readdirSync(root)) {
      candidates.push(path.join(root, pkg, "node_modules", "playwright-core"));
    }
  }
  const npx = path.join(os.homedir(), ".npm", "_npx");
  if (existsSync(npx)) {
    for (const d of readdirSync(npx)) {
      candidates.push(path.join(npx, d, "node_modules", "playwright-core"));
    }
  }
  candidates.push(path.join(ROOT, "node_modules", "playwright-core"));
  for (const c of candidates) {
    const entry = c.endsWith(".mjs") || c.endsWith(".js") ? c : path.join(c, "index.mjs");
    if (existsSync(entry)) return entry;
  }
  return null;
}

const entry = findPlaywright();
if (!entry) {
  console.error(
    "playwright-core not found. Install it with `npm i -g playwright-core` and a\n" +
    "Chromium build (`npx playwright install chromium`), or point CTS_PLAYWRIGHT at an\n" +
    "existing checkout. Without this check nothing loads docs/index.html in a browser,\n" +
    "so a script that fails to parse would go unnoticed while every Python test passed."
  );
  process.exit(2);
}
const { chromium } = await import(pathToFileURL(entry).href);

let failures = 0;
const ok = (m) => console.log(`  ok    ${m}`);
const bad = (m) => { console.log(`  FAIL  ${m}`); failures++; };

// --- static server on a port the OS picks -----------------------------------
const server = createServer(async (req, res) => {
  const rel = (req.url || "/").split("?")[0];
  const file = path.join(DOCS, rel === "/" ? "index.html" : rel);
  if (!file.startsWith(DOCS)) { res.writeHead(403).end(); return; }
  try {
    const body = await readFile(file);
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(body);
  } catch {
    res.writeHead(404).end("not found");
  }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const url = `http://127.0.0.1:${server.address().port}/`;

const served = await (await fetch(url)).text();
if (served.includes(`<title>${TITLE}</title>`)) {
  ok("the port serves this project's page, verified by content and not by status code");
} else {
  bad("the port is serving something else entirely");
}
if (/^<!doctype html>/i.test(served)) ok("doctype is first");
else bad("no doctype at the top of the file");
if (served.includes('<meta charset="utf-8">')) ok("charset declared");
else bad("no charset meta");
if (served.includes('name="viewport"')) ok("viewport declared");
else bad("no viewport meta");

const browser = await chromium.launch();
async function withPage(opts, fn) {
  const page = await browser.newPage(opts);
  await page.goto(url, { waitUntil: "load" });
  if ((await page.title()) !== TITLE) throw new Error("wrong page loaded");
  try { return await fn(page); } finally { await page.close(); }
}

// --- 1 and 2: the script ran, and produced numbers that match the tool -------
const report = JSON.parse(await readFile(path.join(HERE, "..", "docs", "index.html"), "utf8")
  .then((html) => html.match(/<script type="application\/json" id="run-data">(.*?)<\/script>/s)[1]));

await withPage({ viewport: { width: 1100, height: 900 } }, async (page) => {
  const m = await page.evaluate((expected) => {
    if (document.title !== expected) return { wrongPage: document.title };
    return {
      totals: document.getElementById("totals").textContent,
      sources: document.getElementById("sources").textContent,
      claims: document.querySelectorAll(".claim").length,
      tags: [...document.querySelectorAll(".claim .tag")].map((t) => t.textContent.trim()),
      articles: document.querySelectorAll(".article").length,
      text: document.body.innerText,
    };
  }, TITLE);
  if (m.wrongPage) throw new Error(`page changed under us: ${m.wrongPage}`);

  const claims = report.articles.reduce((a, x) => a + x.claims, 0);
  const sup = report.articles.reduce((a, x) => a + x.supported, 0);
  const uns = report.articles.reduce((a, x) => a + x.not_supported, 0);
  const unk = report.articles.reduce((a, x) => a + x.not_checked, 0);

  if (m.totals.includes("…")) {
    bad("#totals still holds its placeholder, so the inline script never ran");
  } else if (m.totals.includes(`${claims} claims`) && m.totals.includes(`${sup} supported`)) {
    ok(`the inline script ran and rendered: ${m.totals}`);
  } else {
    bad(`#totals says "${m.totals}", expected ${claims} claims and ${sup} supported`);
  }
  if (m.sources.includes("cited studies resolved")) ok(`#sources rendered: ${m.sources}`);
  else bad(`#sources was not rendered by the script: "${m.sources}"`);

  if (m.articles === report.articles.length) ok(`${m.articles} article blocks rendered`);
  else bad(`${m.articles} article blocks, expected ${report.articles.length}`);
  if (m.claims === claims) ok(`${m.claims} claim blocks rendered`);
  else bad(`${m.claims} claim blocks, expected ${claims}`);

  const counted = { "SUPPORTED": 0, "NOT SUPPORTED": 0, "NOT CHECKED": 0 };
  for (const t of m.tags) {
    if (t.includes("NOT SUPPORTED")) counted["NOT SUPPORTED"]++;
    else if (t.includes("NOT CHECKED")) counted["NOT CHECKED"]++;
    else if (t.includes("SUPPORTED")) counted["SUPPORTED"]++;
  }
  if (counted["SUPPORTED"] === sup && counted["NOT SUPPORTED"] === uns
      && counted["NOT CHECKED"] === unk) {
    ok(`status tags on the page match the run: ${JSON.stringify(counted)}`);
  } else {
    bad(`status tags ${JSON.stringify(counted)} do not match ${sup}/${uns}/${unk}`);
  }

  for (const needle of ["NOT CHECKED", "Not medical advice", "What this tool cannot do",
                        "Europe PMC"]) {
    if (!m.text.includes(needle)) bad(`the page never says "${needle}"`);
  }
  ok("the caveats and the three-state legend are on the page");
});

// --- 3: status is never carried by colour alone ------------------------------
await withPage({ viewport: { width: 1000, height: 800 } }, async (page) => {
  const m = await page.evaluate((expected) => {
    if (document.title !== expected) return null;
    return [...document.querySelectorAll(".claim")].map((el) => ({
      word: (el.querySelector(".tag") || {}).textContent || "",
      borderStyle: getComputedStyle(el).borderLeftStyle,
    }));
  }, TITLE);
  if (m === null) throw new Error("identity check failed");
  const wordless = m.filter((r) => !/SUPPORTED|NOT CHECKED/.test(r.word));
  if (wordless.length === 0) ok("every claim states its status as a word, not only a colour");
  else bad(`${wordless.length} claims carry no status word`);
  const styles = new Set(m.map((r) => r.borderStyle));
  if (styles.size >= 2) ok(`border style also varies by status: ${[...styles].join(", ")}`);
  else bad(`border style does not vary by status (${[...styles].join(", ")})`);
});

// --- 4: narrow viewport ------------------------------------------------------
await withPage({ viewport: { width: 390, height: 800 } }, async (page) => {
  const m = await page.evaluate((expected) => {
    if (document.title !== expected) return null;
    const de = document.documentElement;
    const inScroller = (el) => {
      for (let n = el.parentElement; n; n = n.parentElement) {
        const ov = getComputedStyle(n).overflowX;
        if (ov === "auto" || ov === "scroll" || ov === "hidden") return true;
      }
      return false;
    };
    const wide = [...document.querySelectorAll("body *")]
      .filter((el) => el.getBoundingClientRect().right > de.clientWidth + 1)
      .filter((el) => !inScroller(el))
      .map((el) => `${el.tagName.toLowerCase()}.${el.className || "(none)"}`);
    // A block whose text cannot wrap keeps its own rect inside the viewport while
    // pushing the root scroll area wider. Rect comparison alone misses it entirely,
    // which is how a 703px scrollWidth hid behind "no element escapes the viewport".
    const bursting = [...document.querySelectorAll("body *")]
      .filter((el) => el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
      .filter((el) => !inScroller(el)
                      && getComputedStyle(el).overflowX === "visible")
      .map((el) => `${el.tagName.toLowerCase()}.${el.className || "(none)"} ` +
                   `(${el.scrollWidth} > ${el.clientWidth}): ` +
                   `${(el.textContent || "").slice(0, 60)}`);
    const tables = [...document.querySelectorAll("table")].map((t) => {
      const holder = t.closest(".numbers");
      return {
        inScroller: !!holder && getComputedStyle(holder).overflowX === "auto",
        scrolls: !!holder && t.scrollWidth > holder.clientWidth,
      };
    });
    return {
      scrollW: de.scrollWidth, clientW: de.clientWidth, wide, bursting, tables,
      bodyOverflowX: getComputedStyle(document.body).overflowX,
      htmlOverflowX: getComputedStyle(de).overflowX,
    };
  }, TITLE);
  if (m === null) throw new Error("identity check failed");

  if (m.bodyOverflowX !== "hidden" && m.htmlOverflowX !== "hidden") {
    ok("nothing hides horizontal overflow, so this probe is not vacuous");
  } else {
    bad("overflow-x: hidden on body or html masks real overflow and voids this check");
  }
  if (m.scrollW <= m.clientW + 1) {
    ok(`no horizontal body scroll at 390px (${m.scrollW} <= ${m.clientW})`);
  } else {
    bad(`body scrolls sideways at 390px: ${m.scrollW} > ${m.clientW}`);
  }
  if (m.wide.length === 0) ok("no element escapes the viewport at 390px");
  else bad(`elements past the right edge at 390px: ${m.wide.slice(0, 6).join(", ")}`);
  if (m.bursting.length === 0) {
    ok("no element's content overflows its own box outside a scroll container");
  } else {
    bad(`content bursting out of its box at 390px: ${m.bursting.slice(0, 4).join(" | ")}`);
  }
  const loose = m.tables.filter((t) => !t.inScroller).length;
  if (m.tables.length && loose === 0) {
    ok(`all ${m.tables.length} table(s) sit in an overflow-x container ` +
       `(${m.tables.filter((t) => t.scrolls).length} actually scroll at 390px)`);
  } else if (!m.tables.length) {
    bad("no tables found, so the scroll-container check proved nothing");
  } else {
    bad(`${loose} of ${m.tables.length} tables are not in a scroll container`);
  }
});

// --- 5: theme, in both directions -------------------------------------------
for (const scheme of ["light", "dark"]) {
  const page = await browser.newPage({ viewport: { width: 1000, height: 800 },
                                       colorScheme: scheme });
  await page.goto(url, { waitUntil: "load" });
  if ((await page.title()) !== TITLE) throw new Error("wrong page during theme check");
  const read = () => page.evaluate((expected) => {
    if (document.title !== expected) return null;
    const s = getComputedStyle(document.body);
    return { bg: s.backgroundColor, fg: s.color,
             attr: document.documentElement.getAttribute("data-theme") };
  }, TITLE);
  const auto = await read();
  await page.click("#theme");
  const flipped = await read();
  await page.click("#theme");
  const back = await read();
  if (!auto || !flipped || !back) throw new Error("identity check failed in theme test");
  if (auto.bg !== flipped.bg) {
    ok(`prefers-color-scheme: ${scheme} -> toggle changes background ${auto.bg} to ${flipped.bg}`);
  } else {
    bad(`prefers-color-scheme: ${scheme} -> the toggle did nothing (${auto.bg})`);
  }
  if (back.bg === auto.bg) ok(`prefers-color-scheme: ${scheme} -> toggling back restores it`);
  else bad(`prefers-color-scheme: ${scheme} -> toggling back gave ${back.bg}, wanted ${auto.bg}`);
  const want = scheme === "dark" ? "light" : "dark";
  if (flipped.attr === want) {
    ok(`prefers-color-scheme: ${scheme} -> data-theme="${want}" overrides the media query`);
  } else {
    bad(`prefers-color-scheme: ${scheme} -> data-theme is ${flipped.attr}, wanted ${want}`);
  }
  await page.close();
}

// --- 6: no remote assets, no console errors ----------------------------------
{
  const page = await browser.newPage();
  const external = [];
  const errors = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(url) && !r.url().startsWith("data:")) external.push(r.url());
  });
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto(url, { waitUntil: "networkidle" });
  if ((await page.title()) !== TITLE) throw new Error("wrong page during asset check");
  await page.click("#theme");
  if (external.length === 0) ok("no requests to any remote host");
  else bad(`the page fetched remote assets: ${external.join(", ")}`);
  if (errors.length === 0) ok("no console errors through load and theme toggle");
  else bad(`console errors: ${errors.join(" | ")}`);
  await page.close();
}

await browser.close();
server.close();
console.log(failures === 0 ? "BROWSER PASS" : `BROWSER FAIL (${failures})`);
process.exit(failures === 0 ? 0 : 1);
