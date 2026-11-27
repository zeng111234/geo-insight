// 全站顶栏 AI 助手 E2E：在没有 app.js 的页面（/studio）真点按钮、真调 DeepSeek、真扣分。
// 背景：此前顶栏按钮是「需 key 未接入」空壳，key 明明配了却让用户以为没弄好。
// 用法：先 python backend/run.py（默认鉴权），再 node backend/scripts/globalassistantcheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8153 node backend/scripts/globalassistantcheck.mjs
// 注意：本脚本会真调一次 DeepSeek（花钱），验证意图层必需。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9476);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-global-asst-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String((r.exceptionDetails.exception?.description) || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
const nav = async (path) => { await send("Page.navigate", { url: BASE + path }); await sleep(2600); if (await ev(`location.pathname`) === "/login") { await ev(`(function(){document.querySelector('input[name=email]').value='demo@example.com';
  document.querySelector('input[name=password]').value='geo-demo-2026';document.querySelector('form').submit();return true})()`); await sleep(1800); await send("Page.navigate", { url: BASE + path }); await sleep(2600); } };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception"); });

  // 工作室页面本身没引 app.js —— 正好验证共享助手自带请求/CSRF/markdown/logo。
  await nav("/studio");
  check(await ev(`location.pathname`) === "/studio", "到达工作室页面", await ev(`location.pathname`));
  check(await ev(`!!document.getElementById('globalAiButton')`), "工作室有全局助手入口");
  check(await ev(`typeof window.GEOAssistantUI === 'function' || !!(window.GEOAssistantUI && window.GEOAssistantUI.create)`), "共享助手脚本已加载");

  await ev(`document.getElementById('globalAiButton').click()`);
  await sleep(400);
  check(await ev(`document.getElementById('aiDrawer').classList.contains('show')`), "顶栏助手抽屉打开");
  const notice = await ev(`(function(){var n=document.querySelector('#aiAssistantBody .notice');return n?n.textContent:''})()`);
  check(/真实数据快照/.test(notice) && /DeepSeek/.test(notice) && /3 分/.test(notice), "抽屉明示真实数据/真调/扣分", notice.slice(0, 60));
  check(await ev(`!!document.getElementById('asstTracker')`), "抽屉可选监控对象");
  check(await ev(`document.getElementById('asstTracker').value !== ''`), "默认选中一个监控对象");

  const balBefore = await ev(`(async function(){var d=await(await fetch('/v1/credits')).json();return d.balance})()`);
  await ev(`document.getElementById('asstQuestion').value='当前提及率怎么样？'`);
  await ev(`document.getElementById('asstSend').click()`);
  let done = false;
  for (let i = 0; i < 90; i++) {
    await sleep(1000);
    const n = await ev(`document.querySelectorAll('#aiAssistantBody .asst-msg.assistant').length`);
    const err = await ev(`document.querySelectorAll('#aiAssistantBody .asst-msg.error').length`);
    if (n > 0 || err > 0) { done = true; break; }
  }
  check(done, "顶栏助手返回（真调完成）", String(done));
  const av = await ev(`(function(){var w=document.querySelector('#aiAssistantBody .asst-msg.assistant .who');
    var svg=w?w.querySelector('.asst-av svg'):null;
    return {hasSvg:!!svg,official:svg?svg.innerHTML.indexOf('M23.748')>=0:false}})()`);
  check(av.hasSvg && av.official, "助手头像用 DeepSeek 官方 logo", JSON.stringify(av).slice(0, 80));
  const answer = await ev(`(function(){var a=document.querySelector('#aiAssistantBody .asst-msg.assistant');return a?a.textContent:''})()`);
  check(answer.length > 8 && !/加载中/.test(answer), "回答已渲染", answer.slice(0, 70));
  const meta = await ev(`(function(){var m=document.querySelector('#aiAssistantBody .asst-msg.assistant .meta');return m?m.textContent:''})()`);
  check(/扣 3 分/.test(meta) && /余额/.test(meta), "显示扣分与余额", meta.slice(0, 60));
  const balAfter = await ev(`(async function(){var d=await(await fetch('/v1/credits')).json();return d.balance})()`);
  check(balAfter === balBefore - 3, "积分真扣 3 分", `${balBefore}→${balAfter}`);
  // 工作室自带 #creditBalance，其余页面用全局徽章——按实际存在的那个检查。
  const badge = await ev(`(function(){var b=document.getElementById('creditBalance')||document.getElementById('globalCreditBalance');return b?b.textContent:''})()`);
  check(badge === balAfter + ' 分', "页面余额徽章同步更新", badge);

  // 首页已有自己的 #assistantBtn，不能再多一个重复入口/抽屉。
  await nav("/");
  check(await ev(`!!document.getElementById('assistantBtn')`), "首页保留原助手入口");
  check(await ev(`!document.getElementById('globalAiButton')`), "首页不重复注入顶栏助手按钮");
  await ev(`document.getElementById('assistantBtn').click()`);
  await sleep(300);
  check(await ev(`!!document.querySelector('#drawerBody .notice') && !!document.getElementById('asstSend')`), "首页助手仍走共享实现");

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 100));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL GLOBAL ASSISTANT CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
