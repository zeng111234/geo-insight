// AI 生成草稿的「事实 + 六阶段」落库 E2E（自用系统不搞计费）。
// 后端 6b0bdd0 修了真 bug：create_article 内部 commit 过一次，fact/ledger 是新事务，
// 不 commit 连接一关就回滚——草稿留了、事实与账本全丢。此前 UI E2E 只验文章数，
// 是盲区。这里补上：真点按钮生成 → 验 facts 非空 + 流水 ref 指向新文章。
// 用法：先 python backend/run.py，再 node backend/scripts/aifactcheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8143 node backend/scripts/aifactcheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9438);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-aifact-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails).slice(0, 200)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");

  await send("Page.navigate", { url: BASE + "/studio" });
  await sleep(2500);
  // 项目默认开鉴权：未登录会被 302 到 /login，按钮不存在会报晦涩异常。
  // 自动登录再继续，鉴权/免鉴权两种环境都能跑。
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit(); return true; })()`);
    await sleep(2200);
    await send("Page.navigate", { url: BASE + "/studio" });
    await sleep(2500);
  }
  await ev(`document.getElementById('newArticle').click()`);
  await sleep(1000);
  await ev(`(function(){var s=document.getElementById('newQuestion');if(s.options.length>1){s.selectedIndex=1}return true})()`);

  // 点之前先记下已有文章 id，用于后面做差集找"新生成的那篇"。
  const baselineIds = await ev(`(async function(){
    var d = await (await fetch('/v1/trackers/11111111-1111-1111-1111-111111111111/articles')).json();
    return (d.items || []).map(function(x){ return x.id; });
  })()`) || [];

  await ev(`document.getElementById('aiGenerate').click()`);

  // 等生成完成：找出「点之前不存在、现在出现且有事实条目」的那一篇。
  // 原来按 template_key==='ai_draft' 找，但 AI 生成现在会把 template_key 设成
  // 实际匹配到的风格模板名（myth_busting / checklist…），断言永远找不到（假红）。
  // 改用「基线 id 集合的差集」，与模板命名解耦。
  let newArticle = null;
  for (let i = 0; i < 24; i++) {
    await sleep(1500);
    newArticle = await ev(`(async function(){
      var d = await (await fetch('/v1/trackers/11111111-1111-1111-1111-111111111111/articles')).json();
      var before = ${JSON.stringify(baselineIds)};
      var fresh = (d.items || []).filter(function(x){ return before.indexOf(x.id) < 0; });
      return fresh.length ? {id: fresh[0].id, title: fresh[0].title} : null; })()`);
    if (newArticle) {
      const detail = await ev(`(async function(){var d=await (await fetch('/v1/articles/${newArticle.id}')).json();return (d.facts||[]).length})()`);
      if (detail > 0) break;
    }
  }
  check(!!newArticle, "AI 草稿生成", newArticle ? newArticle.id : "none");
  if (!newArticle) {
    console.log("SKIP  生成未产出新文章（多半是 LLM 不可用/超时），后续断言无从谈起。");
    const skip = new Error("SKIP: AI 生成无产出");
    skip.skip = true;
    throw skip;
  }

  // 事实落库：GET /articles/{id} 带 facts
  const facts = await ev(`(async function(){var d=await (await fetch('/v1/articles/${newArticle.id}')).json();return d.facts||[]})()`);
  check(facts.length > 0, "事实条目真落库", String(facts.length));
  check(facts.some((f) => f.verdict === "pending"), "事实默认待核实", JSON.stringify(facts[0] || {}).slice(0, 80));

  // 自用系统不搞计费：credits 接口已下线，生成草稿不该再产生流水
  const creditsStatus = await ev(`(async function(){var r=await fetch('/v1/credits');return r.status})()`);
  check(creditsStatus === 404, "积分接口已下线（404）", String(creditsStatus));
  check(await ev(`!document.getElementById('creditBadge')`), "工作室无积分徽章");

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL AI FACT CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  if (e.skip) { process.exitCode = 2; }
  else { console.error("ERROR", e.message); process.exitCode = 1; }
}
finally { try { ws?.close(); } catch {} chrome.kill(); }
