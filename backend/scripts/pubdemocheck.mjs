// 发布页假数据清除 E2E：demo 种子 publication 清空后，页面显示诚实的空状态。
// 背景：用户反馈发布页「很多失败日志和假数据，起不到作用」——4 条 demo-article
// 假回链 + 5 条模拟失败日志。上一轮做展示层标注/折叠，用户仍觉得没用，选择
// 「清掉假数据显空状态」：geo.db 里 9 条 demo publication 物理删除（seed.py
// 的假数据保留作集成测试夹具，不动）。本脚本守清除后的页面状态。
// 用法：先起服务，再 node backend/scripts/pubdemocheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8134 node backend/scripts/pubdemocheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9512);
const EMAIL = process.env.GEO_EMAIL || "demo@example.com";
const PASSWORD = process.env.GEO_PASSWORD || "admin123";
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

  // 浏览器内 fetch 读数据（带 cookie），不用 Node fetch（项目 E2E 规则）
  const pubCount = await evaluate(`(async function(){
    var s=document.querySelector('#tracker');
    var o=[...s.options].find(function(x){return x.text.indexOf('辽征律师事务所')>=0;});
    var tid=o?o.value:s.value;
    var r=await fetch('/v1/trackers/'+tid+'/articles'); var d=await r.json();
    var arts=d.items||[];
    var ds=await Promise.all(arts.map(function(a){return fetch('/v1/articles/'+a.id).then(function(x){return x.json()}).catch(function(){return null});}));
    return ds.reduce(function(n,x){return n+((x&&x.publications)||[]).length;},0);
  })()`);
  check(pubCount === 0, "接口层 demo 发布记录已清空", String(pubCount));

  // 选辽征主对象看页面渲染
  await evaluate(`(function(){
    var s=document.querySelector('#tracker');
    var opt=[...s.options].find(function(o){return o.text.indexOf('辽征律师事务所')>=0;});
    if(opt){s.value=opt.value;s.dispatchEvent(new Event('change',{bubbles:true}));}
    document.querySelector('#load').click(); return true;
  })()`);
  await sleep(2200);

  // 1) 发布记录区空状态 + 引导文案
  const pubMeta = await evaluate(`document.querySelector('#pubMeta')?.textContent || ''`);
  const pubsText = await evaluate(`document.querySelector('#pubs')?.innerText || ''`);
  check(/^0 条/.test(pubMeta), "发布记录计数为 0", pubMeta);
  check(/还没有发布记录/.test(pubsText) && /内容工作室/.test(pubsText), "发布记录区显空状态+引导", pubsText.slice(0, 50));

  // 2) 统计卡片诚实：全 0 / —，无假"成功"
  const stats = await evaluate(`document.querySelector('#stats').innerText.replace(/\\n/g,' ')`);
  check(/发布记录 0 /.test(stats), "统计发布记录 0", stats.slice(0, 70));
  check(/真实发布 0 条/.test(stats), "真实发布 0 条", "");
  check(/—/.test(stats) && /暂无可比窗口/.test(stats), "提及率变化显「—」无假对比", "");
  check(!/演示 \d/.test(stats), "不再显示演示假数据计数", "");

  // 3) 效果对比区空状态
  const impMeta = await evaluate(`document.querySelector('#impMeta')?.textContent || ''`);
  const impText = await evaluate(`document.querySelector('#impact')?.innerText || ''`);
  check(/0 篇有对比/.test(impMeta), "效果对比计数 0", impMeta);
  check(/还没有可对比的发布效果/.test(impText), "效果对比区显空状态", impText.slice(0, 40));

  // 4) 无残留假数据痕迹
  const body = await evaluate(`document.body.innerText`);
  check((body.match(/失败原因/g) || []).length === 0, "无失败日志残留", "");
  check(!/demo-article|演示回链/.test(body), "无假回链/演示标注残留", "");
  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 120));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL PUB DEMO CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
