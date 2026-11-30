// 跨页联动 E2E：跳内容工作室的链接带上当前监控对象，进去自动选中。
// 验证 app.js 全局 click 处理（覆盖侧栏/按钮/动态卡片）+ answer 详情页的单独处理。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9509);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-pagelink2-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String((r.exceptionDetails.exception?.description) || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
async function login() {
  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1800);
  if (await ev("location.pathname") === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  await login();

  // ---- index 页：点侧栏链接带 tracker ----
  await send("Page.navigate", { url: BASE + "/" }); await sleep(2500);
  // 选一个名字明显不同于默认的对象，证明联动真传了对象而不是假绿
  const picked = await ev(`(function(){
    var s=document.getElementById('tracker');
    var opts=Array.from(s.options).filter(function(o){return o.value && /惠策/.test(o.text)});
    // 品牌名不写死「惠策」（旧演示库叫法）。语义是「非第一个对象」——
    // 这正是联动要验的点：切到别的对象后链接是否跟着变。
    var cur = s.value;
    var target=opts[0]||Array.from(s.options).find(function(o){return o.value && o.value!==cur});
    if(!target)return null;
    s.value=target.value;
    s.dispatchEvent(new Event('change',{bubbles:true}));
    return {id:target.value, name:target.text, first: (s.options[0]||{}).value};
  })()`);
  const tid = picked ? picked.id : "";
  // 判据从「不以 11111111 开头」改成「与第一个选项不同」：
  // 演示库里第二个对象也是 11111111-...-111111111112 开头的，
  // 用 id 前缀判断会把合法切换误判成没切（假红）。
  check(!!tid && picked && tid !== picked.first,
    "切到非默认对象做联动验证", picked ? `${String(picked.name).slice(0,12)} (${tid.slice(0,8)})` : "none");
  // 把链接 target 设为 _blank 避免导航导致上下文失效，click 触发 app.js 的 href 改写
  const href2 = await ev(`(function(){
    var a=Array.from(document.querySelectorAll('a[href="/studio"]'))[0];
    if(!a)return '';
    a.target='_blank';
    a.click();
    return a.getAttribute('href');
  })()`);
  check(href2.indexOf("?tracker=") >= 0, "点侧栏链接带上 tracker", href2.slice(0, 70));
  check(href2.indexOf(tid) >= 0, "href 含当前对象 ID", tid.slice(0, 12));

  // ---- studio 页：读参数加载对应对象（studio 用 TRACKER 常量，顶部 label 显示对象名，无 select）----
  await send("Page.navigate", { url: BASE + "/studio?tracker=" + encodeURIComponent(tid) }); await sleep(2500);
  const label = await ev(`(function(){var e=document.getElementById('trackerLabel');return e?e.textContent:''})()`);
  // studio 顶部显示 tracker.name（不是 select 里的 brand_name），按 tid 查真名断言
  const wantName = await ev(`(async function(){var d=await(await fetch('/v1/trackers')).json();
    var t=(d.items||[]).find(function(x){return x.id==='${tid}'});return t?(t.name||''):''})()`);
  check(wantName && label.indexOf(wantName) >= 0 && !/辽征.*律所/.test(label),
    "工作室显示带过来的非默认对象（非演示对象名）", `${label.slice(0, 30)} / ${wantName.slice(0, 20)}`);

  // ---- 不叠加 tracker 参数：回 index 连点两次 ----
  await send("Page.navigate", { url: BASE + "/" }); await sleep(2500);
  const twice = await ev(`(function(){
    var a=Array.from(document.querySelectorAll('a[href="/studio"]'))[0];
    if(!a)return 'no-link';
    a.target='_blank';a.click();a.click();
    return a.getAttribute('href');
  })()`);
  check((twice.match(/\?tracker=/g) || []).length === 1, "重复点击不叠加 tracker 参数", twice.slice(0, 70));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL PAGE LINK CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
