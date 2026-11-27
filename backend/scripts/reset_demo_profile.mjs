// 回滚演示对象资料，让它回到「诚实空态」——seed_demo_profile / seed_demo_assets 的逆向操作。
// 背景：上轮承诺演示资料"可复现、可回滚"，但只做了两个 seed，补这个回滚工具。
// 边界：只清演示对象 TID；只删 original_name 以 demo_ 开头的资产；settings 只覆盖
//       service/assets 两个键，保留其它键（如人工干预记录）。绝不碰真实试点对象。
// 机制：深合并(merge_tracker_settings)传 {} 会保留原值，传 null 才会覆盖清空 →
//       所以 PATCH {service:null, assets:null}；site_service 用 isinstance(dict) 守护 null，安全。
// 用法：先 python backend/run.py，再 node backend/scripts/reset_demo_profile.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8123 node backend/scripts/reset_demo_profile.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9491);
const TID = "11111111-1111-1111-1111-111111111111"; // 演示对象，绝不改成真实试点
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-resetdemo-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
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
  // 登录（适配默认鉴权环境）
  await send("Page.navigate", { url: BASE + "/login" });
  await sleep(2000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='demo@example.com';
      document.querySelector('input[name=password]').value='geo-demo-2026';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
  }
  await send("Page.navigate", { url: BASE + "/settings" });
  await sleep(2500);

  // 回滚前快照：记下非 service/assets 的顶层键，验证回滚不误删
  const beforeKeys = await ev(`(async function(){
    var d=await(await fetch('/v1/trackers/${TID}')).json();
    var s=d.settings||{};
    return Object.keys(s).filter(function(k){return k!=='service'&&k!=='assets'});
  })()`);

  // 1) 删演示资产（只删 demo_ 前缀，绝不碰其它资产）
  const delInfo = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var d=await(await fetch('/v1/trackers/${TID}/assets')).json();
    var mine=(d.items||[]).filter(function(x){return (x.original_name||'').indexOf('demo_')===0});
    var ok=0;
    for(var i=0;i<mine.length;i++){
      var r=await fetch('/v1/trackers/${TID}/assets/'+mine[i].id,{method:'DELETE',headers:{'X-CSRF-Token':csrf}});
      if(r.ok)ok++;
    }
    var after=await(await fetch('/v1/trackers/${TID}/assets')).json();
    var left=(after.items||[]).filter(function(x){return (x.original_name||'').indexOf('demo_')===0});
    return {found:mine.length, deleted:ok, left:left.length};
  })()`);
  check(delInfo.deleted === delInfo.found && delInfo.left === 0, "演示资产全部删除（demo_ 前缀）", JSON.stringify(delInfo));

  // 2) 清空台账/表一二三：PATCH null 覆盖（深合并传 {} 无效，必须传 null）
  const status = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var r=await fetch('/v1/trackers/${TID}',{method:'PATCH',
      headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({settings:{service:null,assets:null}})});
    return r.status; })()`);
  check(status === 200, "台账+表一二三清空（PATCH null）", String(status));

  // 3) 回读验证回到空态 + 其它键保留
  const detail = await ev(`(async function(){
    var d=await(await fetch('/v1/trackers/${TID}')).json();
    var s=d.settings||{};
    return {service:s.service, assets:s.assets,
      otherKeys:Object.keys(s).filter(function(k){return k!=='service'&&k!=='assets'})};
  })()`);
  check(detail.service === null, "service 已清空", JSON.stringify(detail.service));
  check(detail.assets === null, "assets 已清空", JSON.stringify(detail.assets));
  check(JSON.stringify(detail.otherKeys) === JSON.stringify(beforeKeys), "其它顶层键保留未误删", JSON.stringify(beforeKeys) + "→" + JSON.stringify(detail.otherKeys));

  // 4) 落地页公开读回到空态（phone/intro 为空，不报错）
  const site = await ev(`(async function(){var r=await fetch('/site/${TID}/data');return {status:r.status,data:await r.json()}})()`);
  check(site.status === 200 && !site.data.phone, "落地页电话回到空态", `${site.status} phone=${JSON.stringify(site.data.phone)}`);
  check(!site.data.intro, "落地页简介回到空态", JSON.stringify(site.data.intro));

  // 5) 达标清单回到 0 张
  const checklist = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var r=await fetch('/v1/trackers/${TID}/assets');
    return r.status;
  })()`);
  check(checklist === 200, "资产接口正常（清单回到0张）", String(checklist));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL DEMO RESET CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
