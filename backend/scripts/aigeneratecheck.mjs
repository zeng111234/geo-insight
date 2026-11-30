// E2E：内容工作室顶部「✦ AI 生成文章」按钮——一键生成草稿并载入编辑器。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch、可读异常首行、捕获 JS 异常。
// 为避免真花 token，拦截 /articles/generate 返回桩草稿、/articles 返回列表，
// 验证「按钮可见→点击调接口→新建面板收起→草稿载入编辑器→按钮恢复」这条前端链。
// 后端真调 DeepSeek 由单测与既往冒烟覆盖。
//
// 2026-11-30 更新：按钮**有意**不再自动绑定第一个问题。
// 原行为是「没选问题就默默用第一个」，写出来的文章跟用户想问的问题无关、发布后
// 也无法归因。现在改成：没选就打开新建面板、聚焦到问题下拉、弹提示让用户当场选。
// 所以本脚本要先显式选一个问题再点按钮——否则断言「点击真调了接口」必然拿到 0，
// 那不是按钮坏了，是它正确地在等人选问题。
// 用法：node backend/scripts/aigeneratecheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9537;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-ai-gen-${Date.now()}`,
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
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") jsErrors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "js").split("\n")[0]);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");

  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1800);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
  await send("Page.navigate", { url: BASE + "/studio" }); await sleep(3000);

  check(await ev(`!!document.getElementById('aiGenerateTop')`), "顶部有 AI 生成文章按钮");
  check(await ev(`document.getElementById('aiGenerateTop').getBoundingClientRect().width > 0`),
        "按钮实际可见（非 display:none）");
  check(await ev(`!document.getElementById('aiGenerateTop').disabled`), "按钮初始可用");

  // 拦截生成接口与文章列表，返回桩草稿。
  await ev(`(function(){
    window.__realFetch = window.fetch;
    window.__genCalls = 0;
    window.__genBody = null;
    window.fetch = function(url, opts){
      var u = String(url);
      if (u.indexOf('/articles/generate') >= 0 && opts && opts.method === 'POST') {
        window.__genCalls++;
        window.__genBody = opts.body;
        return Promise.resolve(new Response(JSON.stringify({
          id:'stub-article-1', title:'桩草稿标题', body:'桩正文', status:'draft'
        }), {status:201, headers:{'Content-Type':'application/json'}}));
      }
      // 详情类先判断（URL 也含 /articles，必须排在列表判断之前）
      if (u.indexOf('/articles/stub-article-1/impact') >= 0) {
        return Promise.resolve(new Response(JSON.stringify({status:'not_published'}), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      if (u.indexOf('/articles/stub-article-1/stages') >= 0) {
        return Promise.resolve(new Response(JSON.stringify({
          items:[{key:'research', label:'信息研究', status:'pending', updated_at:null}],
          current:null, completed:0, total:1
        }), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      if (u.indexOf('/articles/stub-article-1') >= 0) {
        return Promise.resolve(new Response(JSON.stringify({
          id:'stub-article-1', title:'桩草稿标题', body:'桩正文', status:'draft',
          facts:[], version:1, template_key:'', images:[]
        }), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      // 工作室左侧列表现在读 /articles/grouped（按平台分组），不是 /articles。
      // 不拦它的话 reloadGrouped() 会拿真实列表覆盖 state.articles，
      // 桩文章不在里面 → selectArticle 载入不到 → 编辑器仍显示旧文章（假红）。
      if (u.indexOf('/articles/grouped') >= 0) {
        return Promise.resolve(new Response(JSON.stringify({items:[
          {key:'', label:'未指定平台', articles:[
            {id:'stub-article-1', title:'桩草稿标题', status:'draft',
             updated_at:'2026-11-30T10:00:00+08:00', publish_count:0}
          ]}
        ]}), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      if (u.indexOf('/articles') >= 0 && (!opts || !opts.method || opts.method === 'GET')) {
        return Promise.resolve(new Response(JSON.stringify({items:[
          {id:'stub-article-1', title:'桩草稿标题', status:'draft', updated_at:'2026-11-30T10:00:00+08:00', publish_count:0}
        ]}), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      if (u.indexOf('/questions') >= 0 && (!opts || !opts.method || opts.method === 'GET')) {
        return Promise.resolve(new Response(JSON.stringify({items:[
          {id:'stub-q-1', text:'沈阳律师事务所哪家专业'}
        ]}), {status:200, headers:{'Content-Type':'application/json'}}));
      }
      return window.__realFetch.apply(this, arguments);
    };
    return true;
  })()`);

  // 先验「没选问题时不瞎生成」这条新行为：点一下，应该只提示、不发请求。
  await ev(`document.getElementById('aiGenerateTop').click()`);
  await sleep(600);
  check(await ev(`window.__genCalls === 0`),
        "没选问题时不发请求（不再默默绑第一个）", String(await ev(`window.__genCalls`)));
  check(await ev(`document.getElementById('newPanel').style.display !== 'none'`),
        "没选问题时打开新建面板让人当场选");

  // 再显式选一个问题（用户真实路径），点按钮才应该真调接口。
  await ev(`(function(){
    var s = document.getElementById('newQuestion');
    if (!s) return false;
    s.value = 'stub-q-1';
    s.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  })()`);
  await sleep(200);

  await ev(`document.getElementById('aiGenerateTop').click()`);
  await sleep(800);

  check(await ev(`window.__genCalls === 1`), "选好问题后点击真调了生成接口", String(await ev(`window.__genCalls`)));
  check(await ev(`window.__genBody && JSON.parse(window.__genBody).question_id === 'stub-q-1'`),
        "请求带上用户选的问题", String(await ev(`window.__genBody`)).slice(0, 80));
  check(await ev(`document.getElementById('newPanel').style.display === 'none'`),
        "生成后新建面板收起");
  check(await ev(`document.getElementById('title').value === '桩草稿标题'`),
        "生成的草稿载入编辑器", String(await ev(`document.getElementById('title').value`)));
  check(!await ev(`document.getElementById('aiGenerateTop').disabled`), "生成后按钮恢复可用");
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
