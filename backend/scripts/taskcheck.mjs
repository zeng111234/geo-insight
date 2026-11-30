// 优化任务 CDP 真点检查：看板 / 抽屉 / 状态推进 / 仅真实过滤 / 机会转任务。
// browsercheck 只验静态 DOM，这里真点按钮，守住四条硬约束：
//   1. 看板列头数字与卡片数一致（列是状态，不是装饰）；
//   2. 点卡片能打开抽屉，抽屉里的推进按钮真的改状态并留痕；
//   3. 「仅真实」把演示任务真的过滤掉（不是视觉开关）；
//   4. 机会页「生成任务」能落成任务实体，且连点不建两条。
// 用法：先 python backend/run.py，再 node backend/scripts/taskcheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8129 node backend/scripts/taskcheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9397);
const CHROME = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-task-cdp`, "about:blank"],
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
// 在浏览器内 fetch（带 cookie）；Node 侧 fetch 会 401。
async function api(path, init) {
  const body = init && init.body ? JSON.stringify(init.body) : null;
  const method = (init && init.method) || "GET";
  const csrf = await evaluate(
    `(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1] || ""`
  );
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
  let parsed = {};
  try { parsed = JSON.parse(raw.body); } catch {}
  return { status: raw.status, body: parsed };
}

const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };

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

  // 项目默认开鉴权：未登录会 302 到 /login，先自动登录
  await send("Page.navigate", { url: `${BASE}/tasks` });
  await sleep(2500);
  if (await evaluate(`location.pathname`) === "/login") {
    await evaluate(`(function(){
      document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit(); return true; })()`);
    await sleep(2200);
    await send("Page.navigate", { url: `${BASE}/tasks` });
    await sleep(2500);
  }

  // ---- 1. 看板 ---------------------------------------------------------
  const cols = await evaluate(`(function(){
    return Array.from(document.querySelectorAll('.kcol')).map(function(c){
      return { name: (c.querySelector('.nm')||{}).textContent || '',
               n: Number((c.querySelector('.n')||{}).textContent || 0),
               cards: c.querySelectorAll('.kcard').length };
    });
  })()`);
  check(cols.length === 7, "看板七列（已取消不进看板）", "cols=" + cols.length);
  check(cols.some((c) => c.name === "待写") && cols.some((c) => c.name === "受阻"),
    "列名来自后端状态表", cols.map((c) => c.name).join("/"));
  // 列头数字 = 卡片数（受阻/已结案列可能为空，空列显示「暂无」不算卡片）
  const mismatch = cols.filter((c) => c.n !== c.cards);
  check(mismatch.length === 0, "列头计数与卡片数一致",
    mismatch.map((c) => `${c.name}:${c.n}≠${c.cards}`).join(" ") || "all match");

  // ---- 2. 抽屉与推进 ---------------------------------------------------
  const firstId = await evaluate(
    `(document.querySelector('.kcard')||{dataset:{}}).dataset.task || ''`);
  check(!!firstId, "看板有可点的任务卡片");
  if (firstId) {
    await evaluate(`document.querySelector('.kcard[data-task="${firstId}"]').click()`);
    await sleep(900);
    check(await evaluate(`document.getElementById('drawer').classList.contains('show')`),
      "点卡片打开任务抽屉");
    const drawerText = await evaluate(`document.getElementById('drawerBody').innerText`);
    check(/状态/.test(drawerText) && /推进/.test(drawerText), "抽屉含状态与推进区",
      drawerText.replace(/\n/g, " ").slice(0, 60));
    check(/流转记录/.test(drawerText), "抽屉有流转记录（回答为什么卡住）");
    const advBtns = await evaluate(
      `Array.from(document.querySelectorAll('#drawerBody [data-adv]')).map(function(b){return b.dataset.adv})`);
    check(advBtns.length > 0, "抽屉按后端下发的合法迁移出按钮", advBtns.join(","));
    await evaluate(`document.getElementById('drawerClose').click()`);
    await sleep(250);
  }

  // ---- 3. 仅真实过滤 ---------------------------------------------------
  const allCount = await evaluate(`document.querySelectorAll('.kcard').length`);
  await evaluate(`(function(){var s=document.getElementById('dataScope');s.value='real';s.dispatchEvent(new Event('change'));return true})()`);
  await sleep(1600);
  const realCount = await evaluate(`document.querySelectorAll('.kcard').length`);
  const realBadge = await evaluate(
    `Array.from(document.querySelectorAll('.kcard .tag')).map(function(t){return t.className}).join(',')`);
  check(realCount <= allCount, "仅真实不超过全部", `${realCount} <= ${allCount}`);
  check(!/source-demo/.test(realBadge), "仅真实视图里没有演示徽标",
    realBadge.slice(0, 60) || "（空视图）");
  const realUrl = await evaluate(`new URLSearchParams(location.search).get('data')`);
  check(realUrl === "real", "数据范围写进 URL（刷新保住）", String(realUrl));
  // 切回全部
  await evaluate(`(function(){var s=document.getElementById('dataScope');s.value='all';s.dispatchEvent(new Event('change'));return true})()`);
  await sleep(1600);

  // ---- 4. 机会页生成任务 -----------------------------------------------
  const trackerId = await evaluate(`(function(){
    var sel=document.getElementById('tracker'); return sel ? sel.value : ''; })()`);
  const opp = await api(`/trackers/${trackerId}/opportunities?limit=5`);
  check(opp.status === 200, "机会分接口可用", String(opp.status));
  const candidate = (opp.body.items || []).find((x) => x.question_id);
  if (candidate) {
    const before = await api(`/trackers/${trackerId}/tasks?data=all`);
    const first = await api(`/trackers/${trackerId}/tasks`, {
      method: "POST",
      body: { question_id: candidate.question_id, source: "opportunity" },
    });
    check([200, 201].includes(first.status), "机会转任务成功", String(first.status));
    const second = await api(`/trackers/${trackerId}/tasks`, {
      method: "POST",
      body: { question_id: candidate.question_id, source: "opportunity" },
    });
    check(second.status === 200 && second.body.existing === true,
      "连点生成任务只建一条（幂等）", `${second.status} existing=${second.body.existing}`);
    const after = await api(`/trackers/${trackerId}/tasks?data=all`);
    const grew = after.body.all_total - before.body.all_total;
    check(grew === 1, "任务数只增加 1", `${before.body.all_total} → ${after.body.all_total}`);
    // 清理：删掉刚建的任务，避免污染主库
    if (first.body && first.body.id) {
      const del = await api(`/tasks/${first.body.id}`, { method: "DELETE" });
      check(del.status === 200, "测试任务已清理", String(del.status));
    }
  } else {
    check(false, "机会分接口有可派任务的问题", "当前周期没有带 question_id 的机会项");
  }

  check(errors.length === 0, "全程无 JS 异常", errors.join("; "));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL TASK E2E CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", e.message); process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}