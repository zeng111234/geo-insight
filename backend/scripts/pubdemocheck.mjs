// 发布页演示数据展示 E2E：假回链不计入「成功」、演示提示条、失败原因默认折叠可展开。
// 用户反馈任务发布页「很多失败日志和假数据」——种子 demo 记录的 published 假回链
// 曾让统计卡片显示「其中成功 4 条」，与别处「演示回链非真实发布」自相矛盾；
// 5 条长篇技术失败原因（draft.json/images/服务重启）直铺红字铺满整页。
// 用法：先起服务，再 node backend/scripts/pubdemocheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8134 node backend/scripts/pubdemocheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9512);
const EMAIL = process.env.GEO_EMAIL || "demo@example.com";
const PASSWORD = process.env.GEO_PASSWORD || "geo-demo-2026";
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-pubdemo-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() {
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json();
      const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {}
    await sleep(250);
  }
  throw new Error("no CDP");
}
let id = 0; const pending = new Map(); let ws;
function send(method, params = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function evaluate(expr) { const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) {
    const d = r.exceptionDetails;
    throw new Error(String(d.exception?.description || d.text || "eval error").split("\n")[0]);
  }
  return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) {
    const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception"); });

  const URL = BASE + "/publish";
  await send("Page.navigate", { url: URL });
  await sleep(2800);
  // 默认鉴权：navigate 后落到 /login 就自动登录再回来（项目 E2E 规则）
  if (await evaluate(`location.pathname`) === "/login") {
    await evaluate(`(function(){
      document.querySelector('input[name=email]').value=${JSON.stringify(EMAIL)};
      document.querySelector('input[name=password]').value=${JSON.stringify(PASSWORD)};
      document.querySelector('form').submit(); return true;
    })()`);
    await sleep(2200);
    await send("Page.navigate", { url: URL });
    await sleep(2800);
  }
  check(await evaluate(`location.pathname`) === "/publish", "进入发布页", await evaluate(`location.pathname`));

  // 选辽征主对象（种子发布记录所在对象）
  await evaluate(`(function(){
    var s=document.querySelector('#tracker');
    var opt=[...s.options].find(function(o){return o.text.indexOf('辽征律师事务所')>=0;});
    if(opt){s.value=opt.value;s.dispatchEvent(new Event('change',{bubbles:true}));}
    document.querySelector('#load').click(); return true;
  })()`);
  await sleep(2200);

  const rows = await evaluate(`Array.from(document.querySelectorAll('.pub-row')).map(function(r){
    var a=r.querySelector('a.plain[href]');
    var det=r.querySelector('details.pub-fail');
    return { text:r.innerText.replace(/\\n/g,' '), href:a?a.getAttribute('href'):null,
      hasDetails:!!det, detailOpen:det?det.open:null,
      summary:det?det.querySelector('summary')?.textContent.trim():null,
      fullText:det?det.querySelector('.fail-text')?.textContent.trim():null };
  })`);
  check(rows.length >= 9, "发布记录渲染出来", String(rows.length));

  // 1) 统计卡片：假回链不计成功，单列演示
  const stats = await evaluate(`document.querySelector('#stats').innerText.replace(/\\n/g,' ')`);
  check(/真实发布 0 条/.test(stats), "假回链不计入真实发布成功", stats.slice(0, 90));
  check(/演示 4 条/.test(stats), "假回链单列为演示数", "");
  check(!/成功 4 条/.test(stats), "不再显示自相矛盾的「成功 4 条」", "");

  // 2) 演示提示条
  const demoNote = await evaluate(`document.querySelector('.demo-note')?.textContent || ''`);
  check(/演示种子数据/.test(demoNote), "顶部有演示数据提示条", demoNote.slice(0, 60));

  // 3) 失败原因默认折叠：details 存在但未 open，摘要是定性词，全文在 DOM 里
  const withFail = rows.filter((r) => r.hasDetails);
  const hasDetails = withFail.length >= 5;
  check(hasDetails, "失败原因渲染为可折叠 details", String(withFail.length));
  // 空集合上 every 恒 true 会造成假阳性——每条都先卡 hasDetails，避免变异时误 PASS。
  check(hasDetails && withFail.every((r) => r.detailOpen === false), "失败原因默认折叠（未展开）",
    String(withFail.filter((r) => r.detailOpen).length) + " 条误展开");
  const hasSummary = hasDetails && withFail.every((r) => r.summary && r.summary.length > 0 && r.summary.length < 40);
  check(hasSummary, "折叠摘要是一行定性词", withFail[0] ? withFail[0].summary : "none");
  // 短失败原因（无冒号且 <30 字）摘要即全文，属正常；长原因摘要是定性词、全文包含它。
  const fullKept = hasDetails && withFail.every((r) => r.fullText && r.fullText.length >= r.summary.length &&
    r.fullText.indexOf(r.summary) >= 0);
  check(fullKept, "失败全文保留在展开区（不丢信息）", "");

  // 4) 点开一条 details 能展开看全文
  const opened = await evaluate(`(function(){
    var det=document.querySelector('details.pub-fail');
    if(!det)return null;
    det.querySelector('summary').click(); return det.open;
  })()`);
  check(opened === true, "点摘要能展开看全文", String(opened));

  // 5) 假链仍不可点（回归 publinkcheck 口径）
  const fakeClickable = rows.filter((r) => r.href && /demo-article/i.test(r.href));
  check(fakeClickable.length === 0, "demo 假链仍不可点", String(fakeClickable.length));

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 120));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL PUB DEMO CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
