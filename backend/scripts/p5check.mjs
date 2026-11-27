// 顶栏 CDP 真点检查：AI 助手抽屉真接、无积分徽章（自用系统不搞计费）。
// browsercheck/pagecheck 只验静态 DOM，这里真点按钮，守住
// 「抽屉不是假生成入口、计费 UI 全下线」这两条硬约束。
// 用法：先 python backend/run.py，再 node backend/scripts/p5check.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8129 node backend/scripts/p5check.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9395);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-p5-cdp`, "about:blank"],
  { stdio: "ignore" });
async function target() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const page = list.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(250);
  }
  throw new Error("no CDP page");
}
let id = 0; const pending = new Map(); let ws;
function send(method, params = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
async function evaluate(expr) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) {
    const d = r.exceptionDetails;
    const msg = (d.exception && d.exception.description) || d.text || "未知 JS 异常";
    throw new Error("浏览器执行失败: " + String(msg).split("\n")[0].slice(0, 160));
  }
  return r.result.value;
}
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id);
      m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result);
    }
  };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception");
  });

  await send("Page.navigate", { url: `${BASE}/monitor` });
  await sleep(2500);
  // 项目默认开鉴权：未登录会 302 到 /login，徽章/按钮都不存在。
  // 自动登录后再继续；余额也在浏览器里 fetch（带 cookie），不用 Node fetch（会 401）。
  if (await evaluate(`location.pathname`) === "/login") {
    await evaluate(`(function(){
      document.querySelector('input[name=email]').value='demo@example.com';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit(); return true; })()`);
    await sleep(2200);
    await send("Page.navigate", { url: `${BASE}/monitor` });
    await sleep(2500);
  }
  const creditsStatus = await evaluate(`(async function(){var r=await fetch('/v1/credits');return r.status})()`);
  check(creditsStatus === 404, "积分接口已下线（404）", String(creditsStatus));
  check(!await evaluate(`!!document.getElementById('globalCreditBadge')`), "全局积分徽章已移除");

  const btnText = await evaluate(`(document.getElementById('globalAiButton')||{}).textContent || ''`);
  check(btnText === "AI 助手", "顶部栏有 AI 助手按钮", btnText);

  await evaluate(`document.getElementById('globalAiButton').click()`);
  await sleep(300);
  const drawerOpen = await evaluate(`document.getElementById('aiDrawer').classList.contains('show')`);
  check(drawerOpen, "点按钮打开抽屉");
  const drawerText = await evaluate(`document.getElementById('aiDrawer').innerText`);
  check(/真实数据快照/.test(drawerText) && /DeepSeek/.test(drawerText), "抽屉真接助手",
    drawerText.replace(/\n/g, " ").slice(0, 70));
  check(!/扣|积分|余额/.test(drawerText), "抽屉无计费文案", drawerText.replace(/\n/g, " ").slice(0, 70));
  check(!!await evaluate(`document.getElementById('asstQuestion') && document.getElementById('asstSend')`), "抽屉有真问答表单");
  check(!await evaluate(`!!document.getElementById('globalCreditEntries')`), "积分流水抽屉已移除");
  await evaluate(`document.getElementById('aiDrawerClose').click()`);
  await sleep(200);

  // 打印/详情页不该有按钮
  await send("Page.navigate", { url: `${BASE}/pilot` });
  await sleep(2000);
  const pilotBtn = await evaluate(`!!document.getElementById('globalAiButton')`);
  check(!pilotBtn, "打印页无 AI 助手按钮");

  check(errors.length === 0, "全程无 JS 异常", errors.join("; "));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL P5 E2E CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", e.message); process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
