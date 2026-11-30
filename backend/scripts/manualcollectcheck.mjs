// E2E：问题监控页「立即采集」按钮——点击触发异步采集、轮询状态、完成后刷新。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch（带 cookie）、可读异常首行、捕获 JS 异常。
// 为避免真花 token，拦截 /collect 触发与状态查询返回桩响应，验证前端按钮逻辑；
// 后端真实采集链路由 test_manual_collect.py 单测 + 真实 API 冒烟覆盖。
// 用法：node backend/scripts/manualcollectcheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9499;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-manual-collect-${Date.now()}`,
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
  await send("Page.navigate", { url: BASE + "/monitor" }); await sleep(2400);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
    await send("Page.navigate", { url: BASE + "/monitor" }); await sleep(2400);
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

  check(await ev(`!!document.getElementById('collectBtn')`), "页面有立即采集按钮");
  check(await ev(`document.getElementById('collectBtn').textContent.indexOf('采集')>=0`), "按钮文案含采集");
  check(!await ev(`document.getElementById('collectBtn').disabled`), "按钮初始可用");

  // 拦截 fetch：/collect 触发返回 202+run_id，/collect/{run_id} 状态先 running 后 completed。
  await ev(`(function(){
    window.__realFetch = window.fetch;
    window.__collectCalls = 0;
    window.__statusCalls = 0;
    window.fetch = function(url, opts){
      var u = String(url);
      if (u.indexOf('/collect/') >= 0) {
        window.__statusCalls++;
        var status = window.__statusCalls >= 2 ? 'completed' : 'running';
        return Promise.resolve(new Response(JSON.stringify({
          id:'stub-run', status:status, stats:{inserted:3, failed:0}
        }), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      if (u.indexOf('/collect') >= 0 && opts && opts.method === 'POST') {
        window.__collectCalls++;
        return Promise.resolve(new Response(JSON.stringify({
          run_id:'stub-run', status:'queued'
        }), {status:202, headers:{'Content-Type':'application/json'}}));
      }
      return window.__realFetch.apply(this, arguments);
    };
    return true;
  })()`);

  // 真点按钮
  await ev(`document.getElementById('collectBtn').click()`);
  await sleep(300);
  check(await ev(`window.__collectCalls === 1`), "点击调了触发接口", String(await ev(`window.__collectCalls`)));
  check(await ev(`document.getElementById('collectBtn').disabled`), "采集期间按钮禁用防重复点");
  check(await ev(`document.getElementById('collectBtn').textContent.indexOf('采集中')>=0`), "按钮显示采集中");

  // 等轮询到 completed（2 秒一次，等约 5 秒）
  await sleep(5500);
  check(await ev(`window.__statusCalls >= 2`), "轮询了状态接口", String(await ev(`window.__statusCalls`)));
  check(!await ev(`document.getElementById('collectBtn').disabled`), "完成后按钮恢复可用");
  check(await ev(`document.getElementById('collectBtn').textContent.indexOf('采集中')<0`), "完成后按钮文案恢复");
  check(jsErrors.length === 0, "全程无 JS 异常", jsErrors.join("; ").slice(0, 120));

  console.log(pass + " passed, " + fail + " failed");
  process.exitCode = fail === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", String(e.message || e).split("\n")[0]);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
