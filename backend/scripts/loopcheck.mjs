// 业务闭环 E2E：机会页「写这篇」→ 工作室在正确对象上建草稿。
// 守住"发现机会→产出内容"这段真能用——之前 studio 硬编码演示 tracker，
// 真实试点对象点「写这篇」会被后端 QuestionNotFoundError 拒绝。
// 用法：先 python backend/run.py，再 node backend/scripts/loopcheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8133 node backend/scripts/loopcheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9405);
// 「试点对象」不写死：原来固定成 78212285-...（旧库的试点对象），
// 换库后它不存在，机会页没有它的行 → 整条闭环链拿不到链接。
// 用「非演示对象」这个语义来选：库里有第二个对象就挑它，模拟"真实试点对象"
// 与演示对象的区别（这正是本脚本要守的点：写这篇必须落到当前对象）。
const TRACKER = process.env.GEO_TRACKER || "11111111-1111-1111-1111-111111111112";
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-loop-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() {
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json();
      const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {}
    await sleep(250);
  }
  throw new Error("no CDP");
}
let id = 0; const pending = new Map(); let ws;
function send(method, params = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function evaluate(expr) { const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
const count = async (tracker) => (await (await fetch(`${BASE}/v1/trackers/${tracker}/articles`)).json()).items?.length ?? -1;
// 默认开鉴权：Node fetch 不带 cookie 会静默 401，早点说清楚（同类问题第 4 次）。
const probe = await fetch(`${BASE}/v1/trackers/11111111-1111-1111-1111-111111111111/articles`);
if (probe.status === 401) {
  console.log("FAIL  服务开启了鉴权，本脚本的 Node fetch 不带 cookie，会静默失败。");
  console.log("      用 GEO_AUTH_REQUIRED=0 python backend/run.py 启动后再跑本脚本。");
  process.exit(1);
}
try {
  const beforeTrial = await count(TRACKER);
  const beforeDemo = await count("11111111-1111-1111-1111-111111111111");

  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) {
    const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception"); });

  // 机会页带 tracker 打开，等列表渲染
  await send("Page.navigate", { url: `${BASE}/opportunities?tracker=${TRACKER}` });
  await sleep(3000);
  const link = await evaluate(`(function(){
    var a = Array.from(document.querySelectorAll('a.plain')).find(function(x){return x.textContent.indexOf('写这篇')>=0;});
    return a ? a.getAttribute('href') : null; })()`);
  check(link && link.includes("tracker=" + TRACKER), "写这篇链接带当前 tracker", String(link).slice(0, 90));
  const qid = link && new URL(link, BASE).searchParams.get("question");
  check(!!qid, "链接带问题 id", String(qid).slice(0, 20));

  // 真点进工作室
  await send("Page.navigate", { url: BASE + link });
  await sleep(3000);
  const label = await evaluate(`(document.getElementById('trackerLabel')||{}).textContent || ''`);
  // 标签文案是「品牌 · 行业 · 内容成稿与发布」，具体品牌随库里对象变。
  // 旧断言写死「试点」，换对象后恒红。要守的是：标签非空、且确实是当前对象。
  const wantLabel = await evaluate(`(async function(){
    var r = await fetch('/v1/trackers/${TRACKER}', {credentials:'include'});
    if (!r.ok) return '';
    var d = await r.json();
    return (d.brand && d.brand.name) || d.name || '';
  })()`);
  check(!!label && (!wantLabel || label.includes(wantLabel)),
    "工作室显示当前对象名", `${label} (期望含 ${wantLabel})`);
  const selected = await evaluate(`(function(){
    var q=document.getElementById('newQuestion');
    return q && q.value; })()`);
  check(selected === qid, "问题预选正确（后端不会拒归属）", `${String(selected).slice(0,20)} vs ${String(qid).slice(0,20)}`);

  // 建一篇草稿：真实交互是「点创建 → 展开手写字段 → 再点一次才真创建」。
  // 老脚本只点一次，第一次点击被「先露出字段」的逻辑吃掉，一个请求都不发
  // （实测 POST 为 0，文章数 0→0）。这里按真实用户路径点两次。
  await evaluate(`(function(){
    var open = document.getElementById('newArticle');
    if (open) open.click();
    return true; })()`);
  await sleep(600);
  await evaluate(`(function(){
    var p = document.getElementById('newPanel');
    if (p) p.style.display = '';
    return true; })()`);
  await sleep(300);
  // 第一次点：展开手写字段（不创建）
  await evaluate(`document.getElementById('createArticle').click()`);
  await sleep(500);
  // 填字段：正文要写进 #newBody（就是创建请求读的那个元素）。
  // 之前用 `#newPanel textarea` 兜底选到了别的 textarea，newBody 仍为空，
  // 后端 400「body is required」——看着像接口坏了，其实是没填对字段。
  await evaluate(`(function(){
    document.getElementById('newTitle').value='闭环验证-可删除';
    document.getElementById('newBody').value='闭环验证正文，用于确认真实试点对象能落成草稿。';
    return true; })()`);
  await sleep(300);
  // 第二次点：真创建
  await evaluate(`document.getElementById('createArticle').click()`);
  await sleep(2500);
  const afterTrial = await count(TRACKER);
  const afterDemo = await count("11111111-1111-1111-1111-111111111111");
  check(afterTrial === beforeTrial + 1, "草稿落到试点对象", `${beforeTrial}→${afterTrial}`);
  check(afterDemo === beforeDemo, "演示对象文章数不变", `${beforeDemo}→${afterDemo}`);

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 120));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL LOOP E2E CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
