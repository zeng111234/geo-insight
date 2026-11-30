// E2E：优化机会新口径——不可投的题标「不可投」、排后可投项之后、样本不足显示「—」。
// 用户反馈「优化机会逻辑不完善」，取证发现 5 个问题：分数与建议打架、竞品未配置误判、
// 样本不足分更高、own_rate=1 仍得分、可发占比低拿满分。本轮修前三个 + 分摊竞品权重。
// 后端改动需新代码，脚本用 BASE 指定的实例（默认 8123 旧进程时只验前端标记结构）。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch、可读异常、捕获 JS 异常。
// 用法：node backend/scripts/opportunitycheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123。
// 原来只认 argv[2]，不读 GEO_BASE——批量跑脚本时它静默打回 8123，
// 对着另一个库报「机会列表加载 cards=0」，看起来像接口坏了。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9497;
// TRACKER 不写死：c5baa6a5 是旧演示库的「勋证」对象，换库后不存在，
// 接口返回空 items → 一串断言全红。默认用演示对象，可用 TRACKER_ID 覆盖。
const TRACKER = process.env.TRACKER_ID || "11111111-1111-1111-1111-111111111111";
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-opp-cdp-${Date.now()}`,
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
async function gotoAndLogin(path) {
  await send("Page.navigate", { url: BASE + path }); await sleep(2500);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
    await send("Page.navigate", { url: BASE + path }); await sleep(2500);
  }
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") jsErrors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "js").split("\n")[0]);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  await gotoAndLogin("/opportunities?tracker=" + TRACKER);

  // 1) 页面正常加载机会列表
  const page = await ev(`(function(){
    var cards=[...document.querySelectorAll('.opp')];
    return {count:cards.length, path:location.pathname};
  })()`);
  check(page.count > 0, "机会列表加载", "cards=" + page.count);

  // 2) 浏览器内 fetch 读接口数据，验证新口径字段
  const api = await ev(`(async function(){
    var d=await (await fetch('/v1/trackers/${TRACKER}/opportunities')).json();
    var items=d.items||[];
    return {
      total:items.length,
      hasFeasible:items.every(function(x){return typeof x.feasible==='boolean'}),
      hasCompCfg:items.every(function(x){return typeof x.competitors_configured==='boolean'}),
      infeasibleCount:items.filter(function(x){return !x.feasible}).length,
      // 不可投的不能排在可投的前面
      orderOk:(function(){
        var seenInfeasible=false;
        for(var i=0;i<items.length;i++){
          if(!items[i].feasible)seenInfeasible=true;
          else if(seenInfeasible)return false;
        }
        return true;
      })(),
      insufficientNoScore:items.filter(function(x){return x.status==='insufficient_samples'}).every(function(x){return x.score===null}),
      noCompLabeled:(function(){
        var x=items.filter(function(y){return !y.competitors_configured})[0];
        return !x || (x.reasons||[]).some(function(r){return r.indexOf('未配置竞品')>=0});
      })(),
      notes:d.notes||[]
    };
  })()`);
  check(api.hasFeasible, "每条都有 feasible 字段", String(api.hasFeasible));
  check(api.hasCompCfg, "每条都有 competitors_configured 字段", String(api.hasCompCfg));
  check(api.orderOk, "不可投的排在可投项之后", "infeasible=" + api.infeasibleCount);
  check(api.insufficientNoScore, "样本不足的分数为 null（前端显示—）", String(api.insufficientNoScore));
  check(api.noCompLabeled, "未配竞品有诚实说明", String(api.noCompLabeled));
  check(api.notes.some((n) => n.indexOf("不可投") >= 0), "口径说明含不可投规则", api.notes.length + " 条");

  // 3) 前端 DOM：不可投的题有「不可投」标签 + 按钮文案变化（新后端才有 feasible 字段）
  const dom = await ev(`(function(){
    var cards=[...document.querySelectorAll('.opp')];
    var withLabel=cards.filter(function(c){return c.textContent.indexOf('不可投')>=0}).length;
    var solveChannel=cards.filter(function(c){return c.textContent.indexOf('先解决渠道')>=0}).length;
    return {withLabel:withLabel, solveChannel:solveChannel, cards:cards.length};
  })()`);
  if (api.infeasibleCount > 0) {
    check(dom.withLabel > 0, "不可投的题显示「不可投」标签", JSON.stringify(dom));
    check(dom.solveChannel > 0, "不可投的题按钮变「先解决渠道」", JSON.stringify(dom));
  } else {
    console.log("SKIP  本对象无不可投项，前端标记断言跳过");
  }

  check(jsErrors.length === 0, "无 JS 异常", jsErrors.slice(0, 2).join(" | "));
  console.log(`\n${pass}/${pass + fail} PASSED`);
  if (fail) process.exitCode = 1;
} catch (e) { console.error("ERR " + String(e.message).split("\n")[0]); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
