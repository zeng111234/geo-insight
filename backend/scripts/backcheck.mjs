// E2E：答案详情返回按钮回到来源页——从问题监控点进证据详情，返回该回问题监控。
// 用户反馈「从问题监控点进证据详情，返回直接到工作台，太蠢了」。
// 实现：answer.html 读 document.referrer，同源白名单决定返回目标，兜底工作台。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch、可读异常、捕获 JS 异常。
// 用法：node backend/scripts/backcheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9495;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(existsSync)[0];
const ANSWER = "41717cb2-c49c-4802-b477-a463a4bf9102";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-back-${Date.now()}`,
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
async function login() {
  await send("Page.navigate", { url: BASE + "/" }); await sleep(2400);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") jsErrors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "js").split("\n")[0]);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  await login();

  // 1) 从问题监控点进证据详情：先切到「答案」tab，点真实链接 → referrer=/monitor
  await send("Page.navigate", { url: BASE + "/monitor" }); await sleep(2600);
  await ev(`(function(){
    var t=document.querySelector('[data-tab="answers"]');
    if(t){t.click();return true}return false;
  })()`);
  await sleep(2800); // 等答案列表异步加载
  const clicked = await ev(`(function(){
    var a=[...document.querySelectorAll('a[href*="/answer/"]')][0];
    if(!a)return null;
    a.click(); return a.getAttribute('href');
  })()`);
  await sleep(2600);
  const fromMonitor = await ev(`(function(){
    var b=document.getElementById('backBtn');
    return {path:location.pathname, href:b?b.getAttribute('href'):'', text:b?b.textContent.trim():''};
  })()`);
  check(!!clicked, "问题监控页有证据详情链接", String(clicked));
  check(fromMonitor.path.indexOf("/answer/") >= 0, "已点进答案详情", fromMonitor.path);
  check(fromMonitor.href.indexOf("/monitor") >= 0, "返回按钮指向问题监控", fromMonitor.href);
  check(fromMonitor.text.indexOf("问题监控") >= 0, "返回按钮文案是问题监控", fromMonitor.text);

  // 2) 从工作台点进：referrer=/ → 返回工作台
  await send("Page.navigate", { url: BASE + "/" }); await sleep(2400);
  await ev(`(function(){var a=[...document.querySelectorAll('a[href*="/answer/"]')][0];if(a)a.click();return true})()`);
  await sleep(2400);
  const fromHome = await ev(`(function(){
    var b=document.getElementById('backBtn');return {href:b?b.getAttribute('href'):'',text:b?b.textContent.trim():''};
  })()`);
  check(fromHome.href === "/" || fromHome.href === BASE + "/", "从工作台进返回工作台", fromHome.href);

  // 3) 直接打开答案页（无来源 referrer）→ 兜底工作台
  await send("Page.navigate", { url: "about:blank" }); await sleep(400);
  await send("Page.navigate", { url: BASE + "/answer/" + ANSWER }); await sleep(2600);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
    await send("Page.navigate", { url: BASE + "/answer/" + ANSWER }); await sleep(2600);
  }
  const direct = await ev(`(function(){
    var b=document.getElementById('backBtn');return {referrer:document.referrer,href:b?b.getAttribute('href'):''};
  })()`);
  check(direct.href === "/" || direct.href === BASE + "/", "直接打开兜底回工作台", JSON.stringify(direct));

  check(jsErrors.length === 0, "无 JS 异常", jsErrors.slice(0, 2).join(" | "));
  console.log(`\n${pass}/${pass + fail} PASSED`);
  if (fail) process.exitCode = 1;
} catch (e) { console.error("ERR " + String(e.message).split("\n")[0]); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
