// 上轮审查的 4 个已知问题的 E2E 验证。
// 默认鉴权：navigate 后检测 /login 自动登录；接口在浏览器内 fetch（带 cookie）。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9431);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-known-cdp`, "about:blank"],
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

  // ---- 1. 渠道陈旧提示（真实数据：微信公众号 11-25 检测）----
  await send("Page.navigate", { url: `${BASE}/publish` }); await sleep(3200);
  const ch = await ev(`(function(){
    var rows=Array.from(document.querySelectorAll('#channels tbody tr'));
    var out=rows.map(function(tr){var td=tr.querySelectorAll('td');
      return {name:td[0]?td[0].innerText:'', status:td[1]?td[1].innerText:'', note:td[3]?td[3].innerText:''};});
    return {rows:out, stat:document.getElementById('stats')?document.getElementById('stats').innerText:''};
  })()`);
  const stale = ch.rows.filter((r) => r.status.indexOf("待复核") >= 0);
  check(ch.rows.length > 0, "渠道表有数据", `rows=${ch.rows.length}`);
  check(stale.length > 0, "陈旧渠道标「待复核」", JSON.stringify(stale.map((r) => r.name)).slice(0,80));
  check(stale.every((r) => r.note.indexOf("登录态可能过期") >= 0), "陈旧渠道给复核提示", stale[0] ? stale[0].note.slice(0,50) : "");
  check(ch.stat.indexOf("待复核") >= 0, "统计卡标注待复核数",
    ch.stat.split("\n").filter((x) => x.indexOf("待复核") >= 0).join(" ").slice(0,80));
  const freshConnected = ch.rows.filter((r) => r.status.indexOf("已连接") >= 0);
  check(freshConnected.every((r) => r.note.indexOf("天前") < 0), "新鲜已连接不误标陈旧", `fresh=${freshConnected.length}`);

  // ---- 2. AI 生成重复确认（用桩：同问题已有3篇，confirm 返回 false）----
  await send("Page.navigate", { url: `${BASE}/studio` }); await sleep(3200);
  // 桩：/articles 返回 3 篇同问题文章；/generate 若被调用则记录
  await ev(`(function(){
    window.__genCalled=0;
    var orig=window.fetch;
    window.fetch=function(u,o){
      var url=String(u);
      if(url.indexOf('/articles/generate')>=0 && o && o.method==='POST'){window.__genCalled++;
        return Promise.resolve(new Response('{}',{status:200,headers:{'Content-Type':'application/json'}}));}
      if(url.indexOf('/articles')>=0 && (!o||!o.method||o.method==='GET')){
        return Promise.resolve(new Response(JSON.stringify({items:[
          {id:'a1',question_id:'q1',title:'稿1',tracker_id:'t1'},
          {id:'a2',question_id:'q1',title:'稿2',tracker_id:'t1'},
          {id:'a3',question_id:'q1',title:'稿3',tracker_id:'t1'}
        ]}),{status:200,headers:{'Content-Type':'application/json'}}));}
      return orig(u,o);
    };
    return true;
  })()`);
  // 打开新建面板、选一个有值的问题，再点面板内的 AI 生成
  await ev(`(function(){
    document.getElementById('newArticle').click();return true;})()`);
  await sleep(500);
  // 等顶部按钮的 ensureQuestions() 把问题选项加载出来
  const selReady = await (async () => {
    for (let i = 0; i < 20; i++) {
      const ok = await ev(`(function(){
        var s=document.getElementById('newQuestion');
        return s && Array.from(s.options).some(function(o){return o.value});
      })()`);
      if (ok) return true;
      await sleep(200);
    }
    return false;
  })();
  check(selReady, "问题选项已加载", String(selReady));
  const sel = await ev(`(function(){
    var s=document.getElementById('newQuestion');
    var opts=Array.from(s.options).filter(function(o){return o.value});
    if(opts.length){s.value=opts[0].value;s.dispatchEvent(new Event('change',{bubbles:true}));return true;}
    return false;})()`);
  // 桩里的文章 question_id 必须等于当前选中的问题 ID，否则查重数为 0、不弹确认。
  await ev(`(function(){
    window.__qid=document.getElementById('newQuestion').value;
    var orig=window.fetch;
    window.fetch=function(u,o){
      var url=String(u);
      if(url.indexOf('/articles/generate')>=0 && o && o.method==='POST'){window.__genCalled++;
        return Promise.resolve(new Response('{}',{status:200,headers:{'Content-Type':'application/json'}}));}
      if(url.indexOf('/articles')>=0 && (!o||!o.method||o.method==='GET')){
        return Promise.resolve(new Response(JSON.stringify({items:[
          {id:'a1',question_id:window.__qid,title:'稿1',tracker_id:'t1'},
          {id:'a2',question_id:window.__qid,title:'稿2',tracker_id:'t1'},
          {id:'a3',question_id:window.__qid,title:'稿3',tracker_id:'t1'}
        ]}),{status:200,headers:{'Content-Type':'application/json'}}));}
      return orig(u,o);
    };
    return true;
  })()`);
  // 顶部按钮会自动选第一个问题，直接用它更稳（不依赖面板选项加载）
  await ev(`(function(){document.getElementById('aiGenerateTop').click();return true})()`);
  await sleep(1200);
  const firstClick = await ev(`(function(){return {
    called:window.__genCalled,
    label:document.getElementById('aiGenerateTop').textContent,
    hint:document.getElementById('aiHint') ? document.getElementById('aiHint').textContent : ''
  }})()`);
  check(firstClick.called === 0, "同问题3篇时首次点击不生成", `called=${firstClick.called}`);
  check(firstClick.label.indexOf("再点一次确认") >= 0, "按钮变二次确认文案", firstClick.label.slice(0,40));
  const dupTip = await ev(`(function(){
    var t=Array.from(document.querySelectorAll('.toast')).map(function(x){return x.textContent}).join(' ');
    return (t + ' ' + (document.getElementById('aiHint') ? document.getElementById('aiHint').textContent : '')).slice(0,200);
  })()`);
  check(dupTip.indexOf("已有 3 篇") >= 0, "提示说明已有篇数", dupTip.slice(0,70));

  // 第二次点击：在 5 秒确认窗口内，应真触发生成
  await ev(`(function(){document.getElementById('aiGenerateTop').click();return true})()`);
  await sleep(800);
  check(await ev(`window.__genCalled === 1`), "二次确认后真生成", `called=${await ev('window.__genCalled')}`);

  // ---- 3. 采样口径公式 ----
  await send("Page.navigate", { url: `${BASE}/assets` }); await sleep(3000);
  const formula = await ev(`(function(){
    var cards=Array.from(document.querySelectorAll('#sampling .card'));
    var c=cards.filter(function(x){return x.innerText.indexOf('每日计划采样')>=0})[0];
    return c?c.innerText:'';
  })()`);
  check(formula.indexOf("个模型 × (") >= 0, "采样数显示模型×题数×次数公式", formula.replace(/\n/g," ").slice(0,100));

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0,120));
} catch (e) {
  console.error("ERROR", String(e.message).split("\n")[0]);
  results.push(false);
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL KNOWN ISSUES CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
}
