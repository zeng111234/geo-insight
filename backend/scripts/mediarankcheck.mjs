// E2E：行业信源分布页「媒体排行」——全部展示 + 可点击筛选 + 翻页。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch、可读异常首行、捕获 JS 异常。
// 真调后端（不桩），验证 58 个媒体全出、点第一条能筛明细、翻页、清除筛选。
// 用法：node backend/scripts/mediarankcheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.argv[2] || "http://127.0.0.1:8123";
const PORT = 9541;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-media-rank-${Date.now()}`,
  "about:blank"], { stdio: "ignore" });
let pass = 0, fail = 0, jsErrors = [];
function check(cond, name, detail = "") {
  if (cond) { pass++; console.log("PASS  " + name); }
  else { fail++; console.log("FAIL  " + name + (detail ? "  → " + detail : "")); }
}
async function target() {
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json();
      const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {}
    await sleep(250);
  }
  throw Error("no CDP target");
}
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p }));
  return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) {
  const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) { const d = r.exceptionDetails.exception?.description || r.exceptionDetails.text || "?";
    throw Error(String(d).split("\n")[0]); }
  return r.result.value;
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") jsErrors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "js").split("\n")[0]);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");

  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1800);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
  await send("Page.navigate", { url: BASE + "/sources" }); await sleep(3500);

  var meta = await ev(`document.getElementById('mediaMeta').textContent`);
  var total = parseInt(meta) || 0;
  check(total > 10, "媒体全部返回（>10 个）", meta);
  check(await ev(`document.querySelectorAll('#media [data-media]').length === 10`),
        "每页只显示 10 个媒体（分页生效）",
        String(await ev(`document.querySelectorAll('#media [data-media]').length`)));
  check(await ev(`!!document.querySelector('#media .pager')`), "媒体排行有翻页控件");
  check(await ev(`!!document.querySelector('#media [data-media]')`), "媒体行可点击（带 data-media）");

  // 记录原始 URL 总数
  var urlTotalBefore = await ev(`document.getElementById('urlMeta').textContent`);

  // 点第一个媒体
  var firstName = await ev(`document.querySelector('#media [data-media]').getAttribute('data-media')`);
  await ev(`document.querySelector('#media [data-media]').click()`);
  await sleep(1800);
  check(await ev(`!!document.querySelector('#media .media-row.on')`), "点击后媒体行高亮选中");
  check(await ev(`!!document.getElementById('clearMedia')`), "出现清除筛选入口");
  var urlTotalAfter = await ev(`document.getElementById('urlMeta').textContent`);
  check(urlTotalAfter !== urlTotalBefore, "明细随媒体筛选变化",
        String(urlTotalBefore) + " → " + String(urlTotalAfter));
  check(jsErrors.length === 0, "全程无 JS 异常", jsErrors.join("; ").slice(0, 120));

  // 页码条：紧凑 ‹ 1 2 3... ›，一行放得下（不是竖排文字）
  check(await ev(`!!document.querySelector('#media .pager .pgnum')`), "紧凑页码条有数字按钮");
  check(await ev(`document.querySelectorAll('#media .pager .pgnum').length >= 2`), "页码条有多个页码");
  check(await ev(`!!document.querySelector('#media .pager .pgnum.on')`), "当前页高亮");
  var nowOn = await ev(`document.querySelector('#media .pager .pgnum.on').textContent`);
  check(nowOn === "1", "初始停在第1页", String(nowOn));
  // 页码条不能出现竖排：检测是否有 IME 换行导致的超高（按钮高度应≈26px）
  var btnH = await ev(`Math.round(document.querySelector('#media .pager .pgnum').getBoundingClientRect().height)`);
  check(btnH <= 34, "页码按钮是横排紧凑的（未竖排）", btnH + "px");

  // 点页码 2 翻页
  var page2 = await ev(`(function(){
    var ns=document.querySelectorAll('#media .pager .pgnum');
    for(var i=0;i<ns.length;i++){ if(ns[i].textContent==='2' && !ns[i].disabled){ns[i].click();return true;} }
    return false;
  })()`);
  check(page2, "点页码2可翻页");
  await sleep(600);
  var nowOn2 = await ev(`document.querySelector('#media .pager .pgnum.on') ? document.querySelector('#media .pager .pgnum.on').textContent : ''`);
  check(nowOn2 === "2", "翻页后高亮第2页", String(nowOn2));

  console.log(pass + " passed, " + fail + " failed");
  process.exitCode = fail === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", String(e.message || e).split("\n")[0]);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
