// 验证 8 家 AI 头像全部用官方 logo（SVG/PNG 图形），豆包不再是"豆"字。
// 真浏览器加载页面后调 window.UIModelLogos，检查每个 logo 是图形标签且来自官方来源。
// 用法：先 python backend/run.py，再 node backend/scripts/modellogocheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9496);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-modellogo-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String((r.exceptionDetails.exception?.description) || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
const MODELS = ["deepseek", "doubao", "kimi", "qwen", "yuanbao", "wenxin", "quark", "bing"];
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  // 登录（适配默认鉴权环境）
  await send("Page.navigate", { url: BASE + "/login" });
  await sleep(2000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='demo@example.com';
      document.querySelector('input[name=password]').value='geo-demo-2026';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
  }
  await send("Page.navigate", { url: BASE + "/" });
  await sleep(2500);

  // 1) UIModelLogos 已加载
  const loaded = await ev(`!!(window.UIModelLogos && window.UIModelLogos.MODEL_META)`);
  check(loaded, "model-logos.js 已加载（单一数据源）");

  // 2) 每个模型的 logo 都是图形标签（svg/img），不是文字
  const logos = await ev(`(function(){
    var out={};
    ${JSON.stringify(MODELS)}.forEach(function(k){
      var m=window.UIModelLogos.modelMeta(k);
      out[k]={logo:m.logo||'', label:m.label||''};
    });
    return out;
  })()`);
  for (const k of MODELS) {
    const l = logos[k] || {};
    const isGraphic = /^\s*<(svg|img)\b/i.test(l.logo || "");
    check(isGraphic, `${k} 头像是官方图形`, isGraphic ? (l.logo.trim().startsWith("<svg") ? "SVG" : "PNG") : JSON.stringify(l.logo).slice(0, 40));
  }

  // 3) 豆包不再是"豆"字
  const doubaoIsChar = /^豆$/.test((logos.doubao || {}).logo || "") || (logos.doubao || {}).logo === "豆";
  check(!doubaoIsChar, "豆包不再用「豆」字冒充 logo");

  // 4) 彩色 logo 保留官方配色（豆包蓝绿紫 / 元宝绿 / 文心蓝 / 夸克蓝环）
  const colorChecks = await ev(`(function(){
    var L=window.UIModelLogos.LOGO;
    var has=function(s,sub){return s.indexOf(sub)>=0};
    return {
      doubao: has(L.doubao,'#1e37fc') && has(L.doubao,'#37e1be') && has(L.doubao,'#a569ff'),
      yuanbao: has(L.yuanbao,'#38cf6f'),
      wenxin: has(L.wenxin,'#167adf'),
      deepseek: has(L.deepseek,'#4D6BFE'),
      quark: has(L.quark,'data:image/png;base64')
    };
  })()`);
  check(colorChecks.doubao, "豆包保留官方蓝绿紫配色");
  check(colorChecks.yuanbao, "元宝保留官方绿");
  check(colorChecks.wenxin, "文心保留官方蓝");
  check(colorChecks.deepseek, "DeepSeek 用官方品牌蓝");
  check(colorChecks.quark, "夸克用官网 favicon 蓝环");

  // 5) app.js 的 GEO.modelBadge 实际生成的 HTML：头像区是官方图形，不含手写的「豆」字
  const badge = await ev(`(function(){
    if(!window.GEO || !window.GEO.modelBadge) return {ok:false};
    var h=window.GEO.modelBadge('doubao');
    var av=h.match(/<span class="model-badge-av"[^>]*>([\\s\\S]*?)<\\/span>/);
    var inner=av?av[1]:'';
    return {ok:true, graphic:/<svg|<img/.test(inner), noChar:inner.indexOf('豆')<0, inner:inner.slice(0,50)};
  })()`);
  check(badge.ok && badge.graphic && badge.noChar,
    "modelBadge 头像区是官方图形且无「豆」字", JSON.stringify(badge));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL MODEL LOGO CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
