// 全站审查三处 bug 的 E2E：情感列、资料碎图、工作室品牌名。
// 默认鉴权环境：navigate 后检测 /login 自动登录，接口在浏览器内 fetch（带 cookie）。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9421);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-auditfix-cdp`, "about:blank"],
  { stdio: "ignore" });
async function target() {
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json();
      const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {}
    await sleep(250);
  }
  throw new Error("no CDP page");
}
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p }));
  return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String(r.exceptionDetails.exception?.description || r.exceptionDetails.text).split("\n")[0].slice(0, 160));
  return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
const waitFor = async (e, ms = 6000) => { const end = Date.now() + ms;
  while (Date.now() < end) { if (await ev(e)) return true; await sleep(250); } return false; };

try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id);
      m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(String(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text).split("\n")[0].slice(0,120)); });

  await send("Page.navigate", { url: `${BASE}/login` }); await sleep(1800);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
  }

  // ---- 1. AI 舆情情感列：三态、无「—」----
  await send("Page.navigate", { url: `${BASE}/insight` }); await sleep(3200);
  const emo = await ev(`(function(){
    var rows=Array.from(document.querySelectorAll('#models tbody tr'));
    return rows.map(function(tr){var td=tr.querySelectorAll('td');return td[td.length-1]?td[td.length-1].innerText:''});
  })()`);
  check(Array.isArray(emo) && emo.length > 0, "舆情模型表有数据", JSON.stringify(emo).slice(0,80));
  check(emo.every(function(x){return x.indexOf('—') < 0}), "情感列不再显示「正面 —」", JSON.stringify(emo).slice(0,80));
  check(emo.some(function(x){return x.indexOf('正 ')>=0 && x.indexOf('中 ')>=0 && x.indexOf('负 ')>=0}) ||
        emo.some(function(x){return x.indexOf('样本不足')>=0}), "情感列显示三态或样本不足", JSON.stringify(emo).slice(0,80));

  // ---- 2. 客户资料：图片真加载，无碎图 ----
  await send("Page.navigate", { url: `${BASE}/files` }); await sleep(3000);
  const imgs = await ev(`(async function(){
    var a=Array.from(document.querySelectorAll('#gallery img'));
    var results=await Promise.all(a.map(function(img){
      if(img.complete) return img.naturalWidth>0;
      return new Promise(function(r){img.onload=function(){r(true)};img.onerror=function(){r(false)};setTimeout(function(){r(false)},3000)});
    }));
    return {total:a.length, ok:results.filter(Boolean).length, missing:document.querySelectorAll('#gallery .tag.warn').length};
  })()`);
  check(imgs.total > 0, "资料页有图片", `total=${imgs.total}`);
  check(imgs.ok === imgs.total, "图片全部真加载（无碎图）", `${imgs.ok}/${imgs.total}`);

  // 桩数据验证「文件缺失」兜底分支：拦截 assets 接口，把一条标成 file_exists=false。
  await ev(`(function(){
    window.__origFetch = window.fetch;
    window.fetch = function(u,o){
      var url=String(u);
      if(url.indexOf('/assets')>=0 && (!o||!o.method||o.method==='GET')){
        return window.__origFetch(u,o).then(function(r){return r.json().then(function(d){
          if(d.items && d.items.length){d.items[0].file_exists=false;}
          return new Response(JSON.stringify(d),{status:200,headers:{'Content-Type':'application/json'}});
        })});
      }
      return window.__origFetch(u,o);
    };
    return true;
  })()`);
  await ev(`document.getElementById('load') ? document.getElementById('load').click() : location.reload()`);
  await sleep(1800);
  const missing = await ev(`(function(){
    var warn=document.querySelectorAll('#gallery .tag.warn');
    var txt=document.getElementById('gallery').innerText;
    return {warn:warn.length, hasHint:txt.indexOf('文件缺失')>=0, imgCount:document.querySelectorAll('#gallery img').length};
  })()`);
  check(missing.warn >= 1 && missing.hasHint, "文件缺失时显示提示而非碎图", JSON.stringify(missing));
  await ev(`(function(){window.fetch = window.__origFetch; return true})()`);

  // ---- 3. 工作室品牌名不再写死 ----
  await send("Page.navigate", { url: `${BASE}/studio` }); await sleep(3000);
  const label = await ev(`document.getElementById('trackerLabel') ? document.getElementById('trackerLabel').textContent : ''`);
  // 显示的是 tracker 短名「辽宁辽征 · 律所」，不是写死的全称——恰恰证明动态取值生效。
  check(label.indexOf('辽征') >= 0 && label.indexOf('内容成稿与发布') >= 0,
        "工作室品牌名显示当前对象（非写死全名）", label.slice(0,60));
  check(label.indexOf('国内 AI 品牌可见度') < 0, "写死的旧副标题已消失", label.slice(0,60));

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0,120));
} catch (e) {
  console.error("ERROR", String(e.message).split("\n")[0]);
  results.push(false);
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL AUDIT FIX CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
}
