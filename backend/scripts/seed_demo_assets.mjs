// 给演示对象上传【明确标注 DEMO】的占位图，让资料归档达标清单有内容可核对。
// 只用 demo_assets/ 下带"演示占位图·非真实照片"字样的图，绝不冒充真实律所实景。
// 幂等：先删该对象已有的演示资产，再上传，可重复运行。
// 用法：先 python backend/run.py，再 node backend/scripts/seed_demo_assets.mjs
import { spawn } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9486);
const TID = "11111111-1111-1111-1111-111111111111";
const ASSET_DIR = fileURLToPath(new URL("../data/demo_assets/", import.meta.url));
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-seedasset-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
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

  // 幂等：删掉该对象已有的演示资产（只删 original_name 以 demo_ 开头的）
  const deleted = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var d=await(await fetch('/v1/trackers/${TID}/assets')).json();
    var mine=(d.items||[]).filter(function(x){return (x.original_name||'').indexOf('demo_')===0});
    for(var i=0;i<mine.length;i++){
      await fetch('/v1/trackers/${TID}/assets/'+mine[i].id,{method:'DELETE',headers:{'X-CSRF-Token':csrf}});
    }
    return mine.length; })()`);
  check(true, "清理旧演示资产（幂等）", `删除 ${deleted} 张`);

  // 上传所有占位图
  const files = readdirSync(ASSET_DIR).filter((f) => f.startsWith("demo_") && f.endsWith(".png"));
  let uploaded = 0;
  for (const f of files) {
    const cat = f.split("_")[1]; // portrait/environment/honor/event
    const b64 = readFileSync(ASSET_DIR + f).toString("base64");
    const status = await ev(`(async function(){
      var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
      var bin=Uint8Array.from(atob('${b64}'),c=>c.charCodeAt(0));
      var fd=new FormData(); fd.append('category','${cat}');
      fd.append('file',new Blob([bin],{type:'image/png'}),'${f}');
      var r=await fetch('/v1/trackers/${TID}/assets',{method:'POST',headers:{'X-CSRF-Token':csrf},body:fd});
      return r.status; })()`);
    if (status === 201) uploaded++;
  }
  check(uploaded === files.length, "占位图全部上传", `${uploaded}/${files.length}`);

  const data = await ev(`(async function(){var d=await(await fetch('/v1/trackers/${TID}/assets')).json();return d})()`);
  check(data.items.length >= files.length, "资产列表可见", `${data.items.length} 张`);
  const chk = data.checklist.items.map((x) => `${x.label}:${x.count}/${x.target === null ? "—" : x.target}`).join(" ");
  check(data.checklist.total >= files.length, "达标清单统计正确", `total=${data.checklist.total}`);
  console.log("  清单: " + chk);

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL DEMO ASSET SEED CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
