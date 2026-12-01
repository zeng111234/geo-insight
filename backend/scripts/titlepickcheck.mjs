// 标题候选点击自动保存 E2E：真点候选 → 浏览器内回读 API → 标题真的落库。
// 背景：候选原来只改输入框不保存，切走文章再回来标题就退回旧的。
// 用法：GEO_BASE=http://127.0.0.1:8163 node backend/scripts/titlepickcheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9442);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-titlepick-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) {
  const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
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
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception"); });

  await send("Page.navigate", { url: BASE + "/studio" });
  await sleep(2500);
  // 默认鉴权：未登录会被 302 到 /login，先登录再回来（项目约定）。
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit(); return true; })()`);
    await sleep(2200);
    await send("Page.navigate", { url: BASE + "/studio" });
    await sleep(2500);
  }
  // 找任意一篇草稿文章验证「点候选→自动保存」，不依赖真调生成。
  // 候选按钮是前端状态（生成时返回、不落库），这里注入候选模拟刚生成完的状态。
  const aid = await ev(`(async function(){
    var r=await fetch('/v1/trackers/11111111-1111-1111-1111-111111111111/articles');
    if(!r.ok) return null;
    var d=await r.json();
    var items=(d.items||[]);
    return items.length?items[0].id:null; })()`);
  check(!!aid, "找到草稿文章", String(aid).slice(0, 20));
  if (!aid) throw new Error("没有草稿可测");

  // 选中这篇草稿：前端 selectArticle 会把候选按钮渲染出来（候选只在生成那次返回，
  // 这里直接注入候选，模拟「刚生成完」的状态——测的是点击保存逻辑，不是候选来源）。
  await ev(`(async function(){
    state.titleCandidates=['候选标题A','候选标题B','候选标题C'];
    await selectArticle('${aid}');
    return true; })()`);
  await sleep(1200);
  const candCount = await ev(`document.querySelectorAll('#titleCandidates [data-title]').length`);
  check(candCount >= 2, "标题候选按钮已渲染", String(candCount));

  // 点第二个候选，等自动保存完成
  await ev(`(function(){
    var b=document.querySelectorAll('#titleCandidates [data-title]')[1];
    if(!b) return false; b.click(); return true; })()`);
  await sleep(1500);
  const inputTitle = await ev(`document.getElementById('title').value`);
  check(inputTitle === "候选标题B", "输入框换成选中的候选", inputTitle);

  // 关键：回读 API 确认标题真的落库（不是只改了输入框）
  const savedTitle = await ev(`(async function(){
    var r=await fetch('/v1/articles/${aid}');
    if(!r.ok) return 'HTTP'+r.status;
    var d=await r.json(); return d.title||''; })()`);
  check(savedTitle === "候选标题B", "标题已自动保存落库", savedTitle);
  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 100));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL TITLE PICK CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
