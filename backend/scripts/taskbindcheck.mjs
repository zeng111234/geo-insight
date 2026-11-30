// 任务页「绑定已有文章」兜底入口 E2E：修掉「回写失败提示可手动绑定但没入口」的缺口。
// 默认鉴权环境： navigate 后检测 /login 自动登录，所有接口在浏览器内 fetch（带 cookie）。
// 用临时任务 + 已有草稿验证真链路，最后删任务清理，不污染主库。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9403);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-taskbind-cdp`, "about:blank"],
  { stdio: "ignore" });
async function target() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const page = list.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(250);
  }
  throw new Error("no CDP page");
}
let id = 0; const pending = new Map(); let ws;
function send(method, params = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
async function evaluate(expr) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) {
    const d = r.exceptionDetails;
    const msg = (d.exception && d.exception.description) || d.text || "未知 JS 异常";
    throw new Error("浏览器执行失败: " + String(msg).split("\n")[0].slice(0, 160));
  }
  return r.result.value;
}
async function api(path, init) {
  const body = init && init.body ? JSON.stringify(init.body) : null;
  const method = (init && init.method) || "GET";
  const csrf = await evaluate(`(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1] || ""`);
  const expr = `(async function(){
    var r = await fetch('/v1${path}', {
      method: '${method}',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': ${JSON.stringify(csrf)} },
      ${body ? `body: ${JSON.stringify(body)},` : ""}
    });
    var t = await r.text();
    return { status: r.status, body: t };
  })()`;
  const raw = await evaluate(expr);
  let parsed = {}; try { parsed = JSON.parse(raw.body); } catch {}
  return { status: raw.status, body: parsed };
}
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
const waitFor = async (expr, ms = 6000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await evaluate(expr)) return true; await sleep(250); }
  return false;
};
let taskId = "";

try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id);
      m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result);
    }
  };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception");
  });

  await send("Page.navigate", { url: `${BASE}/tasks` });
  await sleep(2200);
  if (await evaluate(`location.pathname`) === "/login") {
    await evaluate(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit(); return true; })()`);
    await sleep(2000);
    await send("Page.navigate", { url: `${BASE}/tasks` });
    await sleep(2200);
  }
  check(await evaluate(`location.pathname === '/tasks'`), "打开任务页", String(await evaluate(`location.pathname`)));

  const trackerId = await evaluate(`(function(){var s=document.getElementById('tracker');return s?s.value:''})()`);
  check(!!trackerId, "取到当前对象", trackerId);

  // 前置：找一篇已有草稿
  const arts = await api(`/trackers/${trackerId}/articles`);
  const article = (arts.body.items || [])[0];
  check(arts.status === 200 && !!article, "有可绑定的已有文章", `${arts.status} n=${(arts.body.items||[]).length}`);
  if (!article) throw new Error("没有文章，停止后续断言");

  // 建一个临时无稿任务
  const created = await api(`/trackers/${trackerId}/tasks`, {
    method: "POST",
    body: { title: "E2E临时任务-绑定兜底", source: "manual" },
  });
  check([200, 201].includes(created.status) && !!created.body.id, "建临时无稿任务", `${created.status}`);
  if (!created.body.id) throw new Error("建任务失败");
  taskId = created.body.id;

  // 打开该任务抽屉：点卡片或用 URL 不行，直接在页面里调 openTask 不可行（闭包内）。
  // 用搜索框缩小到这条任务，再点表格行。
  await evaluate(`(function(){var q=document.getElementById('q');q.value='E2E临时任务-绑定兜底';
    q.dispatchEvent(new Event('input',{bubbles:true}));return true})()`);
  await evaluate(`document.getElementById('load').click()`);
  check(await waitFor(`document.querySelector('#taskTable tbody tr[data-task="${taskId}"]')`), "搜到临时任务行");
  await evaluate(`(function(){var tr=document.querySelector('#taskTable tbody tr[data-task="${taskId}"]');
    if(!tr)return false;tr.click();return true})()`);
  check(await waitFor(`document.getElementById('drawer').classList.contains('show')`), "抽屉打开");

  check(await evaluate(`!!document.getElementById('bindArticle')`), "抽屉有文章下拉");
  check(await evaluate(`!!document.getElementById('bindArticleBtn')`), "抽屉有绑定按钮");
  check(await waitFor(`(function(){var s=document.getElementById('bindArticle');
    return s && s.options.length > 1 && !document.getElementById('bindArticleBtn').disabled})()`),
    "文章列表异步加载完成", String(await evaluate(`(function(){var s=document.getElementById('bindArticle');return s?s.options.length:0})()`)));

  // 真点绑定（走页面按钮，不是直接调接口）——验证前端接线
  await evaluate(`(function(){var s=document.getElementById('bindArticle');s.value=${JSON.stringify(article.id)};
    s.dispatchEvent(new Event('change',{bubbles:true}));return true})()`);
  await evaluate(`document.getElementById('bindArticleBtn').click()`);
  check(await waitFor(`!document.getElementById('drawer').classList.contains('show') ||
    !document.getElementById('bindArticleBtn')`, 8000), "绑定后抽屉重渲染（入口消失）");

  // 回读任务确认文章真绑上、状态推进到 writing
  const after = await api(`/tasks/${taskId}`);
  check(after.status === 200 && after.body.article && after.body.article.id === article.id,
    "文章已绑到任务", after.body.article ? after.body.article.id.slice(0, 8) : "无 article");
  check(["writing", "review", "publishing", "observing"].includes(after.body.status),
    "任务状态推进（不再是待写）", after.body.status);

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 100));
} catch (e) {
  console.error("ERROR", String(e.message).split("\n")[0]);
  results.push(false);
} finally {
  if (taskId) {
    try {
      await api(`/tasks/${taskId}`, { method: "DELETE" });
      console.log("CLEANUP 临时任务已删除");
    } catch (e) { console.log("CLEANUP 失败（需手动删）:", taskId); }
  }
  try { ws?.close(); } catch {}
  chrome.kill();
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL TASK BIND CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
}
