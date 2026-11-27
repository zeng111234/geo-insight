// 同平台多发布账号 E2E：添加账号→同平台出现多账号→删除→未知平台拒绝。
// 走真浏览器带 cookie + CSRF，副本库验证，不污染主库。
// 来源：007 已去掉 UNIQUE(tenant,platform)，本脚本守新增的 create/delete 接口与前端渲染。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8157";
const PORT = Number(process.env.GEO_CDP_PORT || 9507);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-multich-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String((r.exceptionDetails.exception?.description) || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
const TAG = "E2E_" + Date.now();
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  const errors = [];
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") {
      errors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "").split("\n")[0].slice(0, 120));
    }
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); }
  };
  await send("Page.enable"); await send("Runtime.enable");
  // 登录（适配默认鉴权）
  await send("Page.navigate", { url: BASE + "/login" });
  await sleep(2000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='demo@example.com';
      document.querySelector('input[name=password]').value='geo-demo-2026';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
  }
  await send("Page.navigate", { url: BASE + "/studio" });
  await sleep(2500);

  // 起点：wechat 平台账号数
  const before = await ev(`(async function(){var d=await(await fetch('/v1/channels')).json();
    return (d.items||[]).filter(function(c){return c.platform_key==='wechat'}).length})()`);

  // 1) 平台下拉加载、添加区存在
  const opts = await ev(`(function(){var s=document.getElementById('addAccountPlatform');
    return {has:s&&s.options.length>0, count:s?s.options.length:0,
      addBtn:!!document.getElementById('addAccountBtn')}})()`);
  check(opts.has && opts.addBtn, "平台下拉与添加按钮存在", JSON.stringify(opts));

  // 2) 添加一个账号（同平台 wechat）
  const added = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var r=await fetch('/v1/channels',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({platform_key:'wechat',account_name:'${TAG}'})});
    return {status:r.status, body:await r.json()};
  })()`);
  check(added.status === 201 && added.body.account_name === TAG,
    "添加账号成功（同平台）", `${added.status} ${JSON.stringify(added.body).slice(0, 70)}`);

  // 3) 同平台账号数 +1，前端渲染两个卡片
  const after = await ev(`(async function(){var d=await(await fetch('/v1/channels')).json();
    return (d.items||[]).filter(function(c){return c.platform_key==='wechat'}).length})()`);
  check(after === before + 1, "同平台账号数 +1", `${before}→${after}`);
  await ev(`(function(){var b=document.getElementById('addAccountBtn');return b?b.click():false})()`);
  // 用界面添加再验渲染（第二次添加，唯一名）
  await ev(`(function(){document.getElementById('addAccountName').value='${TAG}_ui';return true})()`);
  await send("Runtime.evaluate", { expression: `(function(){document.getElementById('addAccountBtn').click();return true})()` });
  await sleep(1500);
  const uiCount = await ev(`(function(){var cards=document.querySelectorAll('#channels .channel');
    var accts=Array.from(cards).filter(function(c){return c.textContent.indexOf('${TAG}')>=0});
    return accts.length})()`);
  check(uiCount >= 2, "前端渲染同平台多个账号卡片", `${uiCount} 张含TAG`);

  // 4) 未知平台返回 400
  const bad = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var r=await fetch('/v1/channels',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({platform_key:'not_a_platform',account_name:'x'})});
    return r.status;
  })()`);
  check(bad === 400, "未知平台被拒绝", String(bad));

  // 5) 删除刚加的两个 TAG 账号（无发布记录）
  const del = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var d=await(await fetch('/v1/channels')).json();
    var mine=(d.items||[]).filter(function(c){return (c.account_name||'').indexOf('${TAG}')===0});
    var ok=0;
    for(var i=0;i<mine.length;i++){
      var r=await fetch('/v1/channels/'+mine[i].id,{method:'DELETE',headers:{'X-CSRF-Token':csrf}});
      if(r.ok)ok++;
    }
    return {found:mine.length, deleted:ok};
  })()`);
  check(del.found >= 2 && del.deleted === del.found, "删除 TAG 账号成功", JSON.stringify(del));

  // 6) 回到起点数量
  const restored = await ev(`(async function(){var d=await(await fetch('/v1/channels')).json();
    return (d.items||[]).filter(function(c){return c.platform_key==='wechat'}).length})()`);
  check(restored === before, "删除后回到起点数量", `${before}→${restored}`);
  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 100));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL MULTI CHANNEL CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
