// E2E：引用链接展示修复——demo 示例链接不可点、真采集链接照常可点。
// 背景：demo 种子答案的引用全是 *.example.com 占位域名（RFC 2606 保留、无真实页面），
// 原来渲染成能点的「打开」，用户点了打不开。修展示层：示例链接标成不可点 +「示例」，
// 真采集链接不受影响。验证走真浏览器 CDP，遵守项目 E2E 鉴权规则：
// 默认鉴权环境自动登录、浏览器内 fetch（带 cookie）、异常可读首行、捕获 JS 异常。
// 用法：node backend/scripts/citecheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";

// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9491;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(existsSync)[0];
// 答案 ID 不写死：原来固定成旧演示库的两个 UUID，换库/重新 seed 后它们不存在，
// 于是整段断言变成「页面加载成功」都过不了的假红（和 d3aae9ce 那次同一类坑）。
// 现在按引用特征动态找：demo=引用全是 example.com 占位域名，real=引用是真实域名。
// 要指定就传 GEO_DEMO_ANSWER / GEO_REAL_ANSWER。
let DEMO_ANSWER = process.env.GEO_DEMO_ANSWER || "";
let REAL_ANSWER = process.env.GEO_REAL_ANSWER || "";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-citecheck-${Date.now()}`,
  "about:blank"], { stdio: "ignore" });

let pass = 0, fail = 0;
function check(cond, name, detail = "") {
  if (cond) { pass++; console.log("PASS  " + name); }
  else { fail++; console.log("FAIL  " + name + (detail ? "  → " + detail : "")); }
}

async function target() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const p = list.find((t) => t.type === "page");
      if (p) return p.webSocketDebuggerUrl;
    } catch {}
    await sleep(250);
  }
  throw Error("no CDP target");
}

let id = 0;
const pending = new Map();
let ws;
let jsErrors = [];
function send(m, p = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method: m, params: p }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
async function ev(expr) {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) {
    const d = r.exceptionDetails.exception?.description || r.exceptionDetails.text || "unknown";
    throw Error(String(d).split("\n")[0]);
  }
  return r.result.value;
}
async function gotoAndLogin(path) {
  await send("Page.navigate", { url: BASE + path });
  await sleep(2400);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit(); return true;
    })()`);
    await sleep(2000);
    await send("Page.navigate", { url: BASE + path });
    await sleep(2400);
  }
}

try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") {
      jsErrors.push(String(m.params?.exceptionDetails?.exception?.description ||
        m.params?.exceptionDetails?.text || "js error").split("\n")[0]);
    }
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result);
    }
  };
  await send("Page.enable");
  await send("Runtime.enable");

  // 公共函数存在
  await gotoAndLogin("/");
  check(await ev(`typeof citationLinkHtml === 'function'`), "公共 citationLinkHtml 已加载");
  check(await ev(`typeof isExampleCitationUrl === 'function'`), "公共 isExampleCitationUrl 已加载");

  // 动态挑答案：demo = 引用全落在示例占位域名；real = 有真实域名引用。
  // 判定口径直接调页面上的 isExampleCitationUrl（markdown.js 唯一实现），
  // 不在这里另写一份正则——两份口径迟早会漂移。
  if (!DEMO_ANSWER || !REAL_ANSWER) {
    const picked = await ev(`(async function(){
      var TRACKERS = ['11111111-1111-1111-1111-111111111111'];
      var demos = [], reals = [];
      for (const t of TRACKERS) {
        var r = await fetch('/v1/trackers/' + t + '/answers?limit=200', {credentials:'include'});
        if (!r.ok) continue;
        var d = await r.json();
        for (const a of (d.items || [])) {
          var c = await fetch('/v1/answers/' + a.id, {credentials:'include'});
          if (!c.ok) continue;
          var cj = await c.json();
          var cites = cj.citations || [];
          if (!cites.length) continue;
          var urls = cites.map(function(x){ return x.url || ''; });
          var allExample = urls.every(function(u){ return isExampleCitationUrl(u); });
          var anyReal = urls.some(function(u){ return u && !isExampleCitationUrl(u); });
          if (allExample && !demos.length) demos.push(a.id);
          if (anyReal && !reals.length) reals.push(a.id);
          if (demos.length && reals.length) break;
        }
        if (demos.length && reals.length) break;
      }
      return {demo: demos[0] || '', real: reals[0] || ''};
    })()`);
    DEMO_ANSWER = DEMO_ANSWER || (picked && picked.demo) || "";
    REAL_ANSWER = REAL_ANSWER || (picked && picked.real) || "";
    console.log(`INFO  动态选中 demo=${DEMO_ANSWER || "(未找到)"} real=${REAL_ANSWER || "(未找到)"}`);
  }
  if (!DEMO_ANSWER || !REAL_ANSWER) {
    console.log("SKIP  库里找不到「引用全是 example.com」或「有真实域名引用」的答案；");
    console.log("      这两个样本是该脚本的验证对象，缺了就不是样式问题。");
    console.log("      可用 GEO_DEMO_ANSWER=<id> GEO_REAL_ANSWER=<id> 显式指定。");
    const skip = new Error("SKIP: 缺少可验证的答案样本");
    skip.skip = true;
    throw skip;
  }

  // 1) demo 答案页：示例链接不可点，且带「示例」标记
  await gotoAndLogin(`/answer/${DEMO_ANSWER}`);
  const demo = await ev(`(function(){
    var links = [...document.querySelectorAll('.body a, .bubble a')];
    var mocks = [...document.querySelectorAll('.cite-mock')];
    return {
      path: location.pathname,
      linkCount: links.length,
      mockCount: mocks.length,
      mockHasHref: mocks.some(function(x){ return x.hasAttribute('href'); }),
      mockText: mocks.map(function(x){ return x.textContent.trim(); }),
      mockTitle: mocks.length ? mocks[0].getAttribute('title') : '',
      tables: document.querySelectorAll('table').length
    };
  })()`);
  check(demo.path.includes(DEMO_ANSWER), "demo 答案页加载成功", demo.path);
  check(demo.mockCount >= 2, "demo 示例引用被标成不可点", "mock=" + demo.mockCount);
  check(!demo.mockHasHref, "示例引用没有 href（点不开）", String(demo.mockHasHref));
  check(demo.mockText.some((t) => t.indexOf("示例") >= 0), "示例引用带「示例」标记", JSON.stringify(demo.mockText));
  check(!!demo.mockTitle && demo.mockTitle.indexOf("占位") >= 0, "示例引用有解释性 title", demo.mockTitle);

  // 2) 真采集答案页：真实链接照常可点（不能被误伤）
  await gotoAndLogin(`/answer/${REAL_ANSWER}`);
  const real = await ev(`(function(){
    var links = [...document.querySelectorAll('.body a, .bubble a')];
    var mocks = [...document.querySelectorAll('.cite-mock')];
    return {
      path: location.pathname,
      linkCount: links.length,
      hrefs: links.map(function(a){ return a.getAttribute('href'); }).filter(Boolean),
      mockCount: mocks.length,
      hasSyxr: links.some(function(a){ return (a.getAttribute('href')||'').indexOf('syxrlaw.com') >= 0; }),
      hasBaidu: links.some(function(a){ return (a.getAttribute('href')||'').indexOf('baike.baidu.com') >= 0; })
    };
  })()`);
  check(real.path.includes(REAL_ANSWER), "真采集答案页加载成功", real.path);
  check(real.linkCount >= 2, "真采集引用仍是可点链接", "links=" + real.linkCount);
  check(real.mockCount === 0, "真采集引用没有被误标成示例", "mock=" + real.mockCount);
  check(real.hasSyxr && real.hasBaidu, "真实域名 href 保留", JSON.stringify(real.hrefs));

  // 3) monitor 页答案引用列表：公共函数同样生效（证明覆盖到第二处）
  await gotoAndLogin("/monitor");
  const monitor = await ev(`(function(){
    // 直接验证列表渲染函数用的公共函数：注入一条示例引用走 cite-item 渲染路径不稳，
    // 这里验证公共函数在此页可用 + 全页无裸 example.com 可点链接。
    var bad = [...document.querySelectorAll('a[href]')].filter(function(a){
      return /example\.(com|net|org)|example-[\w-]+\.com/i.test(a.getAttribute('href')||'');
    });
    return { citationFn: typeof citationLinkHtml, badLinks: bad.length };
  })()`);
  check(monitor.citationFn === "function", "monitor 页公共函数可用", monitor.citationFn);
  check(monitor.badLinks === 0, "monitor 页无裸露的 example 可点链接", "bad=" + monitor.badLinks);

  // 4) 无 JS 异常
  check(jsErrors.length === 0, "无 JS 异常", jsErrors.slice(0, 2).join(" | "));

  console.log(`\n${pass}/${pass + fail} PASSED`);
  if (fail) process.exitCode = 1;
} catch (e) {
  if (e.skip) { process.exitCode = 2; }
  else {
    console.error("ERR " + String(e.message).split("\n")[0]);
    process.exitCode = 1;
  }
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
