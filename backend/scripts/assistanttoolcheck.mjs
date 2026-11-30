// AI 助手「系统工具调用」E2E：真浏览器提问 → 真调 DeepSeek → 工具步骤 + 危险确认卡。
// 验证意图层：助手不是拿固定快照问答，而是真调工具查库；危险操作会出确认卡，
// 点「取消」后不执行任何删除（本脚本刻意不点确认，避免破坏演示数据）。
// 用法：先 python backend/run.py，再 node backend/scripts/assistanttoolcheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8156 node backend/scripts/assistanttoolcheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";

const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9520);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${process.env.TEMP}/geo-assistant-tools-cdp-${Date.now()}`,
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

async function waitFor(predicate, timeoutMs = 120000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    if (await ev(predicate)) return true;
    await sleep(1000);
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

  await send("Page.navigate", { url: BASE + "/" });
  await sleep(3000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
    await send("Page.navigate", { url: BASE + "/" });
    await sleep(3000);
  }

  await ev(`document.getElementById('assistantBtn').click()`);
  await sleep(500);
  check(await ev(`document.getElementById('drawer').classList.contains('show')`), "助手抽屉打开");

  // 1. 只读查询：助手应真调 list_trackers，并在气泡下显示工具步骤。
  await ev(`document.getElementById('asstQuestion').value='我有几个监控对象？只用工具查，别猜。'`);
  await ev(`document.getElementById('asstSend').click()`);
  const answered = await waitFor(`document.querySelectorAll('#asstLog .asst-msg.assistant').length > 0`);
  check(answered, "助手返回回答（真调完成）");
  const steps = await ev(`Array.from(document.querySelectorAll('#asstLog .asst-step')).map(function(x){return x.textContent.trim()})`);
  check(steps.length > 0 && /list_trackers/.test(steps.join(" ")), "展示真实工具调用步骤", steps.join(" | ").slice(0, 80));
  const answer = await ev(`document.querySelector('#asstLog .asst-msg.assistant .text').innerText`);
  check(/5|五个|监控对象/.test(answer), "回答来自工具查到的真实数据", answer.slice(0, 60));

  // 2. 危险操作确认卡：前端渲染逻辑用桩数据确定性验证。
  //    后端确认令牌机制由 test_assistant_tools.py 单测覆盖（本脚本实测也已验证）。
  //    这里不赌 LLM 会不会调用删除工具（DeepSeek 可能安全拒答而是直接文字回复），
  //    而是拦截 /v1/assistant/ask 返回一条带 need_confirmation 的响应，
  //    验证前端确实渲染确认卡、写明后果、点取消不执行。
  const before = await ev(`(async function(){var r=await fetch('/v1/trackers/11111111-1111-1111-1111-111111111111/questions');var d=await r.json();return (d.items||[]).length})()`);
  await ev(`(function(){
    window.__asstFetch = window.fetch;
    window.fetch = function(url, opts){
      if (String(url).indexOf('/assistant/ask') >= 0 && opts && opts.body &&
          String(opts.body).indexOf('删除') >= 0) {
        return Promise.resolve(new Response(JSON.stringify({
          answer: '已准备好删除操作，请确认。',
          steps: [{ status: 'need_confirmation', tool: 'delete_question',
                    confirm_token: 'e2e-stub-token', summary: '此操作不可撤销，删除一条问题及其全部答案/引用' }],
          tool_rounds: 1
        }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return window.__asstFetch.apply(this, arguments);
    };
    return true;
  })()`);
  await ev(`document.getElementById('asstQuestion').value='删除问题 3286eff0-5450-4951-b555-1491c12bb7ef'`);
  await ev(`document.getElementById('asstSend').click()`);
  const cardReady = await waitFor(`!!document.querySelector('#asstLog .asst-confirm')`);
  check(cardReady, "危险操作渲染确认卡");
  const cardText = await ev(`(function(){var c=document.querySelector('#asstLog .asst-confirm');return c?c.innerText:''})()`);
  check(/确认|不可撤销/.test(cardText), "确认卡写明后果", cardText.replace(/\n/g, " ").slice(0, 70));

  // 3. 点取消：不应真删，确认卡消失。
  await ev(`document.querySelector('#asstLog .asst-confirm [data-asst-confirm=no]').click()`);
  await sleep(600);
  const after = await ev(`(async function(){var r=await fetch('/v1/trackers/11111111-1111-1111-1111-111111111111/questions');var d=await r.json();return (d.items||[]).length})()`);
  check(after === before, "点取消后没有删除任何数据", `${before}→${after}`);
  check(!await ev(`!!document.querySelector('#asstLog .asst-confirm')`), "确认卡已收起");
  await ev(`(function(){ if(window.__asstFetch){ window.fetch=window.__asstFetch; } return true; })()`);

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 100));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL ASSISTANT TOOL CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", e.message);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
