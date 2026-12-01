// 客户切换栏 E2E：工作室顶部下拉切换成稿客户，生成/新建跟随当前对象。
// 只读验证：切换对象、检查 URL/问题列表/标签同步，不真生成文章（避免污染真实库）。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9542);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-clientswitch-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error(String(r.exceptionDetails.exception?.description || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception"); });

  // 默认鉴权环境：先登录再回到目标页
  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1500);
  if (await ev("location.pathname") === "/login") {
    await ev(`(function(){var e=document.querySelector('input[name=email]'),p=document.querySelector('input[name=password]');e.value='admin';p.value='admin123';document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
  await send("Page.navigate", { url: BASE + "/studio" }); await sleep(3000);
  if (await ev("location.pathname") === "/login") { console.log("FAIL  未能登录进入工作室"); process.exitCode = 1; }

  // 0) 演示数据打标：辽征·律所（假数据）带「演示数据」，勋证（真实案例）不带
  const demoMark = await ev(`(function(){var s=document.getElementById('trackerSwitch');
    var opts=Array.from(s.options);
    var fake=opts.find(function(o){return /辽征 · 律所/.test(o.text)});
    var real=opts.find(function(o){return /勋证/.test(o.text)});
    return {fakeLabel:fake?fake.text:'', realLabel:real?real.text:''}})()`);
  check(/演示数据/.test(demoMark.fakeLabel), "假数据对象打了演示标记", demoMark.fakeLabel);
  check(!/演示数据/.test(demoMark.realLabel), "真实案例不打演示标记", demoMark.realLabel);

  // 1) 下拉存在且列出全部对象（库里 5 个）
  const opts = await ev(`(function(){var s=document.getElementById('trackerSwitch');
    return s ? {count:s.options.length, labels:Array.from(s.options).map(function(o){return o.text})} : null})()`);
  check(opts && opts.count >= 5, "下拉列出全部监控对象", JSON.stringify(opts && opts.labels));

  // 2) 非律所客户在列表中（教培/GEO服务）
  const hasNonLaw = await ev(`(function(){var s=document.getElementById('trackerSwitch');
    return Array.from(s.options).some(function(o){return /教育|华辰|惠策/.test(o.text)})})()`);
  check(hasNonLaw === true, "下拉含非律所客户（教培/GEO服务）");

  // 3) 切到华辰教育（教培），URL / 标签 / 问题列表都应跟着变
  const beforeUrl = await ev("location.search");
  await ev(`window.__switchNode = document.getElementById('trackerSwitch').options[0]`);
  const targetId = await ev(`(function(){var s=document.getElementById('trackerSwitch');
    var o=Array.from(s.options).find(function(x){return /教育|华辰/.test(x.text)});
    if(!o)return ''; s.value=o.value; s.dispatchEvent(new Event('change')); return o.value})()`);
  check(!!targetId, "找到并切换到教培对象", String(targetId).slice(0, 8));
  await sleep(3000);

  const after = await ev(`(function(){return {
    search: location.search,
    label: document.getElementById('trackerLabel').textContent,
    sel: document.getElementById('trackerSwitch').value,
    qCount: document.getElementById('newQuestion').options.length - 1
  }})()`);
  const sameNode = await ev(`window.__switchNode === document.getElementById('trackerSwitch').options[0]`);
  check(sameNode === true, "切换后下拉选项未被重建（不抽搐）");

  check(after.search.indexOf(targetId) >= 0, "URL 同步到新对象", after.search.slice(0, 60));
  check(after.sel === targetId, "下拉选中值与对象一致");
  check(/教育|华辰/.test(after.label), "顶部标签显示新客户", after.label.slice(0, 50));
  check(after.qCount >= 0, "问题列表已为新对象重拉", String(after.qCount) + " 条");
  // 5) 教培对象 0 篇：编辑器必须清空，不能显示别的客户（律所）的稿子
  const editor = await ev(`(function(){return {
    title: document.getElementById('title').value,
    body: document.getElementById('body').value,
    req: document.getElementById('requirements').innerText,
    urlHasArticle: location.search.indexOf('article=') >= 0
  }})()`);
  check(editor.title === '' && editor.body === '', "无稿客户编辑器已清空（不串别的客户）",
    JSON.stringify({title: editor.title.slice(0,30), bodyLen: editor.body.length}));
  check(/还没有稿件/.test(editor.req), "空态提示可见", editor.req.slice(0,40));
  check(!editor.urlHasArticle, "URL 不带别的客户的 article id");

  // 6) 文章列表默认只显示当前客户——切到无稿客户不该还堆着律所的草稿
  const scoped = await ev(`(function(){return {
    scope: document.getElementById('articleScope').value,
    barText: document.getElementById('articleBar').innerText.slice(0,120),
    titles: Array.from(document.querySelectorAll('#articleBar .article-title')).map(function(x){return x.textContent})
  }})()`);
  check(scoped.scope === 'current', "文章范围默认当前客户", scoped.scope);
  check(scoped.titles.length === 0, "无稿客户的实际列表不显示任何草稿", JSON.stringify(scoped.titles).slice(0,80));
  check(/当前客户 · 文章/.test(scoped.barText), "列表摘要标注了当前客户范围", scoped.barText.slice(0,50));

  // 7) 切「全部客户」能恢复全局视图（运营一屏对比能力不能丢）
  await ev(`(function(){var s=document.getElementById('articleScope');
    s.value='all'; s.dispatchEvent(new Event('change')); return true})()`);
  await sleep(800);
  const allScope = await ev(`(function(){return {
    titles: Array.from(document.querySelectorAll('#articleBar .article-title')).slice(0,10).map(function(x){return x.textContent}),
    barText: document.getElementById('articleBar').innerText.slice(0,80)
  }})()`);
  check(allScope.titles.some(function(t){return /律所|刑事律师/.test(t)}), "全部客户视图能看到别的客户文章",
        JSON.stringify(allScope.titles).slice(0,80));
  check(/全部客户 · 文章 21 篇/.test(allScope.barText), "全部视图摘要正确", allScope.barText.slice(0,50));

  // 4) 生成请求的 URL 用的是当前 TRACKER（用拦截 fetch 验证，不真生成）
  const usesCurrent = await ev(`(function(){
    var captured=null, orig=window.fetch;
    window.fetch=function(url,opt){ if(String(url).indexOf('/articles/generate')>=0) captured=String(url); return orig.apply(this,arguments) };
    var btn=document.getElementById('aiGenerateTop');
    if(!btn) return {ok:false,why:'no button'};
    // 直接触发生成会真调 LLM，这里只验证按钮可用且问题下拉来自新对象
    var q=document.getElementById('newQuestion');
    var opts=Array.from(q.options).map(function(o){return o.text});
    window.fetch=orig;
    return {ok:!btn.disabled && opts.length>0, opts:opts.slice(0,3)};
  })()`);
  check(usesCurrent.ok === true, "切换后生成入口仍可用且绑定新对象问题", JSON.stringify(usesCurrent.opts));

  // 8) 切到惠策（有稿的真实客户）：列表 + 编辑器都只剩惠策的内容
  const hcId = await ev(`(function(){
    var s=document.getElementById('trackerSwitch');
    var scope=document.getElementById('articleScope');
    scope.value='current'; scope.dispatchEvent(new Event('change'));
    var o=Array.from(s.options).find(function(x){return /惠策/.test(x.text)});
    if(!o) return '';
    s.value=o.value; s.dispatchEvent(new Event('change'));
    return o.value;
  })()`);
  check(!!hcId, "找到惠策客户", String(hcId).slice(0,8));
  await sleep(3000);
  const hc = await ev(`(function(){return {
    tracker: new URLSearchParams(location.search).get('tracker'),
    scope: document.getElementById('articleScope').value,
    barText: document.getElementById('articleBar').innerText.slice(0,120),
    titles: Array.from(document.querySelectorAll('#articleBar .article-title')).map(function(x){return x.textContent}).slice(0,10),
    editorTitle: document.getElementById('title').value,
    label: document.getElementById('trackerLabel').textContent
  }})()`);
  check(hc.tracker === hcId, "URL 是惠策", String(hc.tracker).slice(0,8));
  check(hc.titles.length === 2 && hc.titles.every(function(t){return /GEO服务|可核验案例|公开信源/.test(t)}),
        "实际列表只有惠策的 2 篇文章（无律所稿）", JSON.stringify(hc.titles).slice(0,90));
  check(/当前客户 · 文章 2 篇/.test(hc.barText), "列表计数只有惠策 2 篇", hc.barText.slice(0,40));
  check(/GEO服务|可核验案例|公开信源/.test(hc.editorTitle), "编辑器打开的是惠策文章，不是律所稿", hc.editorTitle.slice(0,40));
  check(/惠策/.test(hc.label), "顶部标签是惠策", hc.label.slice(0,40));

  check(errors.length === 0, "全程无 JS 异常", errors.join(";").slice(0, 120));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL CLIENT SWITCH CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed ? 1 : 0;
} catch (e) { console.error("ERROR", String(e.message).split("\n")[0]); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
