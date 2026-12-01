// 问题监控页「＋ 添加问题」E2E：真浏览器点按钮 → 弹窗 → 追加两条 → 问题数 6→8。
// 验证意图层：按钮在监控页可达、走的是追加到当前问题集（不新建集、能去重）。
// 用法：先起服务，再 node backend/scripts/addquestioncheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8157 node backend/scripts/addquestioncheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";

const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const TRACKER = "d3aae9ce-cb61-468a-9ab2-51d2f4d28bf1"; // 惠策 · GEO服务
const PORT = Number(process.env.GEO_CDP_PORT || 9540);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${process.env.TEMP}/geo-addq-cdp-${Date.now()}`,
  "about:blank",
], { stdio: "ignore" });

async function target() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const l = await r.json();
      const p = l.find((t) => t.type === "page");
      if (p) return p.webSocketDebuggerUrl;
    } catch {}
    await sleep(250);
  }
  throw Error("no cdp");
}
let id = 0;
const pending = new Map();
let ws;
function send(m, p = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method: m, params: p }));
  return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej }));
}
async function ev(e) {
  const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) {
    const d = r.exceptionDetails.exception?.description || r.exceptionDetails.text || "unknown";
    throw new Error(String(d).split("\n")[0].slice(0, 160));
  }
  return r.result.value;
}
const results = [];
const check = (ok, label, extra = "") => {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`);
};
async function waitFor(predicate, timeoutMs = 30000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    if (await ev(predicate)) return true;
    await sleep(500);
  }
  return false;
}

try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id);
      pending.delete(m.id);
      p.resolve(m.result);
    }
  };
  await send("Page.enable");
  await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception");
  });

  // 免鉴权临时端口用 URL 指定对象；默认鉴权环境先登录。
  await send("Page.navigate", { url: `${BASE}/monitor?tracker=${TRACKER}` });
  await sleep(3000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
    await send("Page.navigate", { url: `${BASE}/monitor?tracker=${TRACKER}` });
    await sleep(3000);
  }
  await waitFor(`!!document.getElementById('addQuestionBtn')`);

  const before = await ev(`(async function(){var d=await (await fetch('/v1/trackers/${TRACKER}/questions')).json();return d.summary.total})()`);
  check(before === 6, "初始问题数为 6", String(before));

  check(await ev(`!!document.getElementById('addQuestionBtn')`), "监控页有「＋ 添加问题」按钮");
  await ev(`document.getElementById('addQuestionBtn').click()`);
  await sleep(700);
  check(await ev(`document.getElementById('addQuestionDrawer').open`), "点击后弹窗打开");
  const scope = await ev(`document.getElementById('aqScope').innerText`);
  check(/已有 6 个问题/.test(scope), "弹窗显示当前问题数（证明确认的是现有集）", scope);

  await ev(`document.getElementById('aqText').value='* 惠策测试核心问题甲\\n惠策测试长尾问题乙'`);
  await ev(`document.querySelector('#addQuestionForm button[type=submit]').click()`);
  await waitFor(`!document.getElementById('addQuestionDrawer').open`);

  const after = await ev(`(async function(){var d=await (await fetch('/v1/trackers/${TRACKER}/questions')).json();return d.summary})()`);
  check(after.total === 8, "追加后问题数变 8", `${before}→${after.total}`);
  check(after.core === 7 && after.long_tail === 1, "* 标核心分层正确", JSON.stringify(after));

  // 重复导入应被去重，问题数不变
  await ev(`document.getElementById('addQuestionBtn').click()`);
  await sleep(500);
  await ev(`document.getElementById('aqText').value='惠策测试长尾问题乙'`);
  await ev(`document.querySelector('#addQuestionForm button[type=submit]').click()`);
  await waitFor(`!document.getElementById('addQuestionDrawer').open`, 15000);
  const dedup = await ev(`(async function(){var d=await (await fetch('/v1/trackers/${TRACKER}/questions')).json();return d.summary.total})()`);
  check(dedup === 8, "重复问题被去重", `8→${dedup}`);

  // 没有新建问题集（仍是原来那一个）
  const sets = await ev(`(async function(){var d=await (await fetch('/v1/trackers/${TRACKER}/question-sets')).json();return (d.items||[]).length})()`);
  check(sets === 1, "没有新建问题集", `问题集数 ${sets}`);

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 100));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL ADD-QUESTION CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", e.message);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
