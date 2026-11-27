// 演示资料落库后的端到端验收：台账/表一二三/照片 → 落地页/资料归档/台账回显。
// 配合 seed_demo_profile.mjs + seed_demo_assets.mjs 使用，确认演示数据真的串通全链。
// 用法：先 python backend/run.py，再 node backend/scripts/seededprofilecheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9490);
const TID = "11111111-1111-1111-1111-111111111111"; // 演示对象
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-seedcheck-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String((r.exceptionDetails.exception?.description) || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");

  // 落地页（公开）：HTML 可达 + data 有演示资料。注意页面是 JS 渲染，别在 HTML 源码里找电话。
  const siteRes = await fetch(BASE + "/site/" + TID);
  const html = await siteRes.text();
  check(siteRes.status === 200 && html.length > 500, "公开落地页 HTML 可访问", `${siteRes.status} len=${html.length}`);
  const sd = await (await fetch(BASE + "/site/" + TID + "/data")).json();
  check(sd.phone === "400-DEMO-000" && (sd.intro || "").includes("演示"), "落地页 data 读到演示资料", sd.phone);

  // 登录态页面
  await send("Page.navigate", { url: BASE + "/login" });
  await sleep(2000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='demo@example.com';
      document.querySelector('input[name=password]').value='geo-demo-2026';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
  }
  await send("Page.navigate", { url: BASE + "/files" });
  await sleep(2500);
  const chk = await ev(`document.getElementById('checklist').innerText`);
  // files.html 渲染成「3 张 3 / 10」，中间有空格，别用 /3\/10/ 硬匹配
  check(/形象照/.test(chk) && /3\s*\/\s*10/.test(chk), "资料归档达标清单有演示张数", chk.slice(0, 50).replace(/\n/g, " "));
  const gal = await ev(`document.querySelectorAll('#gallery img').length`);
  check(gal >= 10, "资料归档画廊显示占位图", `${gal} 张`);

  await send("Page.navigate", { url: BASE + "/settings" });
  await sleep(2500);
  await ev(`(function(){var s=document.getElementById('tracker');
    var o=Array.from(s.options).find(x=>x.value==='${TID}');
    if(o){s.value='${TID}';s.dispatchEvent(new Event('change'))}})()`);
  await sleep(2000);
  check((await ev(`document.getElementById('ldgPackage').value`)).includes("演示"), "台账表单回显演示套餐");
  check((await ev(`document.getElementById('t3Words').value`)).includes("刑事辩护"), "表三词回显");
  const asst = await ev(`document.getElementById('t1AssetStatus').textContent`);
  check(/已归档\s*10/.test(asst), "台账照片字段显示真实归档数", asst.slice(0, 50));
  check(await ev(`!!document.getElementById('t3FillImport')`), "表三填入导入框按钮在");

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL SEEDED PROFILE CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
