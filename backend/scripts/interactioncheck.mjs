// 真实浏览器交互冒烟：用 CDP 点按钮，而不是只看 DOM 有没有渲染。
//
// 为什么单独要这一层：browsercheck.mjs 只证明"JS 跑完、数据渲染出来了"，
// 但删除确认这种交互——弹框是否弹出、名称不对时按钮是否禁用、取消是否真的不删——
// 只有真点一遍才知道。它守的是不可逆操作，值得每次改动都回归。
//
// 用 Node 22 自带的全局 WebSocket，不装 puppeteer/playwright。
// 用法：先 python backend/run.py，再 node backend/scripts/interactioncheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8124 node backend/scripts/interactioncheck.mjs
// 指定浏览器：GEO_CHROME="C:\path\to\chrome.exe"
//
// 注意：这一轮会点「暂停」再「恢复」，不留状态；删除弹框点的是「取消」，
// 不会真的删数据。真删的测试在 tests/integration/test_tracker_delete.py 里用事务回滚做。
// 首页下钻抽屉是只读交互（点卡片看样本、看口径、关闭），不改任何数据。

import { spawn } from "node:child_process";
import { existsSync } from "node:fs";

const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9355);
const CANDIDATES = [
  process.env.GEO_CHROME,
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].filter(Boolean);
const CHROME = CANDIDATES.find(existsSync);
if (!CHROME) {
  console.error("没有找到 Chrome/Edge。用 GEO_CHROME 指定浏览器路径。");
  process.exit(1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
  `--remote-debugging-port=${PORT}`,
  "--window-size=1680,1000",
  `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-interactioncheck`,
  "about:blank",
], { stdio: "ignore" });

async function target() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const page = list.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch { /* 浏览器还在起 */ }
    await sleep(250);
  }
  throw new Error("拿不到 CDP 页面，浏览器可能没起来");
}

let id = 0;
const pending = new Map();
let ws;
function send(method, params = {}) {
  const mid = ++id;
  ws.send(JSON.stringify({ id: mid, method, params }));
  return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
}
async function evaluate(expr) {
  const r = await send("Runtime.evaluate", {
    expression: expr, awaitPromise: true, returnByValue: true,
  });
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
}

// 默认开鉴权：接口一律在浏览器里 fetch（带会话 cookie 与 CSRF），
// Node 侧 fetch 不带 cookie 会静默 401，判断全乱。项目里同类坑已出现多次。
async function api(path, options = {}) {
  const method = options.method || "GET";
  const csrf = method === "GET" ? "" :
    "document.cookie.split(';').forEach(function(c){var p=c.trim().split('=');" +
    "if(p[0]==='geo_csrf')headers['X-CSRF-Token']=decodeURIComponent(p.slice(1).join('='));});";
  const body = options.body
    ? `init.body = ${JSON.stringify(typeof options.body === "string" ? options.body : JSON.stringify(options.body))};`
    : "";
  return await evaluate(`(async function(){
    var headers = ${JSON.stringify(options.headers || {})};
    ${csrf}
    var init = { method: ${JSON.stringify(method)}, headers: headers };
    ${body}
    var res = await fetch(${JSON.stringify(path)}, init);
    var data = await res.json().catch(function(){ return {}; });
    return { status: res.status, data: data };
  })()`);
}

const results = [];
const check = (ok, label, extra = "") => {
  results.push(ok);
  console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`);
};

try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id);
      pending.delete(m.id);
      m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result);
    }
  };
  await send("Page.enable");
  await send("Runtime.enable");

  // 默认鉴权环境：打开首页，遇到登录页就自动登录，后续浏览器内 fetch 带 cookie。
  await send("Page.navigate", { url: BASE + "/" });
  await sleep(2400);
  if (await evaluate(`location.pathname`) === "/login") {
    await evaluate(`(function(){
      document.querySelector('input[name=email]').value = 'admin';
      document.querySelector('input[name=password]').value = 'admin123';
      document.querySelector('form').submit();
      return true;
    })()`);
    await sleep(2000);
  }

  const errors = [];
  ws.addEventListener("message", (e) => {
    const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") {
      errors.push(m.params.exceptionDetails.text || "exception");
    }
  });

  // 所有后续导航的页面都注入 print 桩：headless 下真弹打印对话框会卡住，
  // 用可观测的计数桩验证「按钮确实调了 window.print」，而不是只验按钮存在。
  await send("Page.addScriptToEvaluateOnNewDocument", {
    source: "window.__printCount = 0; window.print = function () { window.__printCount++; };",
  });

  await send("Page.navigate", { url: `${BASE}/monitor` });
  await sleep(3500);

  // 1. 对象头按钮齐全且顺序与参考系统一致
  // 「立即采集」是 a48db42 加的（本机手动补采，不用配定时任务），断言曾漏跟红过。
  // 新增按钮时要同步这里——顺序本身就是契约，不是"有没有"就算过。
  const labels = await evaluate(`
    Array.from(document.querySelectorAll('.mon-head .acts > *')).map(e => e.textContent.trim())
  `);
  check(
    JSON.stringify(labels) === JSON.stringify(["下载报告", "表格浏览", "导出", "立即采集", "刷新", "暂停", "删除", "编辑"]),
    "对象头 8 个按钮，顺序同参考系统", labels.join(" | ")
  );

  // 2. 删除不再要确认：没有确认弹窗/手打输入框，按钮直接可点。
  //    真删除放到后面临时对象上验，不在这里删掉主对象（后续暂停/恢复还要用）。
  check(await evaluate(`!document.getElementById('delDialog')`), "删除确认弹窗已移除");
  check(await evaluate(`!document.getElementById('delInput')`), "手打名称确认已移除");
  check(await evaluate(`document.getElementById('deleteBtn').disabled === false`), "删除按钮直接可用");

  // 5. 暂停 → 按钮变「恢复」+ 标签「已暂停」
  await evaluate(`document.getElementById('pauseBtn').click()`);
  await sleep(1200);
  const paused = await evaluate(`({
    btn: document.getElementById('pauseBtn').textContent.trim(),
    tag: document.getElementById('objStatus').textContent.trim(),
  })`);
  check(paused.btn === "恢复" && paused.tag === "已暂停", "暂停生效", `${paused.btn}/${paused.tag}`);

  // 6. 恢复回去，别把演示数据留在暂停态
  await evaluate(`document.getElementById('pauseBtn').click()`);
  await sleep(1200);
  const resumed = await evaluate(`({
    btn: document.getElementById('pauseBtn').textContent.trim(),
    tag: document.getElementById('objStatus').textContent.trim(),
  })`);
  check(resumed.btn === "暂停" && resumed.tag === "监控中", "恢复生效", `${resumed.btn}/${resumed.tag}`);

  // 7. 新建抽屉：点「＋ 新建」打开右侧抽屉，字段齐全
  await evaluate(`document.getElementById('newTracker').click()`);
  await sleep(300);
  check(await evaluate(`document.getElementById('newDrawer').open`) === true, "点新建打开右侧抽屉");
  const fields = await evaluate(`
    ['ntWebsite','ntName','ntBrand','ntKeywords','ntIndustry','ntRegion','ntAliases','ntCompetitors','ntQuestions']
      .map(function (i) { return !!document.getElementById(i); })
  `);
  check(fields.every(Boolean), "抽屉字段齐全（官网/名称/品牌/核心词/行业/地区/别名/竞品/问题）", fields.join(","));

  // 8. 取消关闭抽屉，不新建对象
  await evaluate(`document.getElementById('ntCancel').click()`);
  await sleep(200);
  check(await evaluate(`!document.getElementById('newDrawer').open`) === true, "取消关闭抽屉");

  // 8b. 表单提交真建对象 + 下拉同步（E1e 真 bug：建完 select 没重建，选不中新对象）
  // 会写库，用产品自己的 DELETE 接口清理，finally 兜底保证不留脏数据。
  const TEMP_NAME = "CDP交互检查临时对象";
  let createdId = null;
  const optionsBefore = await evaluate(`document.querySelectorAll('#tracker option').length`);
  try {
    await evaluate(`document.getElementById('newTracker').click()`);
    await sleep(600);
    const channels = await evaluate(`({
      total: document.querySelectorAll('#ntChannels label').length,
      enabled: document.querySelectorAll('#ntChannels input:not([disabled])').length,
      offLabel: document.getElementById('ntChannels').textContent.indexOf('未接入') >= 0,
    })`);
    check(channels.total === 16, "渠道清单渲染 16 格", `${channels.total} 格`);
    check(channels.enabled === 3 && channels.offLabel, "已接入 3 个可勾、未接入照实标注",
      `可勾 ${channels.enabled} / 标注未接入 ${channels.offLabel}`);
    await evaluate(`(function () {
      document.getElementById('ntName').value = ${JSON.stringify(TEMP_NAME)};
      document.getElementById('ntBrand').value = '交互检查品牌';
      document.getElementById('ntWebsite').value = 'https://example.com/check';
      document.getElementById('ntKeywords').value = '检查词A, 检查词B';
      document.getElementById('ntQuestions').value = '检查问题一？\\n*核心检查问题？';
    })()`);
    // 真实点击「创建」，不是 dispatchEvent——与用户动作一致
    await evaluate(`document.querySelector('#newTrackerForm button[type=submit]').click()`);
    await sleep(1800);

    const list = (await api('/v1/trackers')).data;
    const created = (list.items || []).find((t) => t.name === TEMP_NAME);
    createdId = created ? created.id : null;
    check(!!createdId, "表单提交真建出对象（接口可查）", createdId || "未创建");

    // P1：新字段真落库——从接口详情读回，不是只看输入框填过
    if (createdId) {
      const detail = (await api(`/v1/trackers/${createdId}`)).data;
      check(detail.website === "https://example.com/check", "官网地址落库并可回显", detail.website || "空");
      const kw = (detail.keywords || []).map((x) => (typeof x === "string" ? x : x.text || "")).join(",");
      check(kw.indexOf("检查词A") >= 0 && kw.indexOf("检查词B") >= 0, "核心词落库", kw || "空");
      const qs = (await api(`/v1/trackers/${createdId}/questions`)).data;
      const texts = (qs.items || []).map((q) => q.text).join("|");
      check(texts.indexOf("检查问题一") >= 0 && texts.indexOf("核心检查问题") >= 0,
        "监控问题落库", `${(qs.items || []).length} 条`);
      const core = (qs.items || []).some((q) => q.text.indexOf("核心检查") >= 0 && q.tier === "core");
      check(core, "* 开头的问题设为核心",
        (qs.items || []).map((q) => `${q.text}:${q.tier}`).join(" | "));
    }

    const afterSubmit = await evaluate(`({
      options: document.querySelectorAll('#tracker option').length,
      selected: document.getElementById('tracker').value,
      drawerOpen: document.getElementById('newDrawer').open,
    })`);
    check(afterSubmit.options === optionsBefore + 1, "创建后下拉新增一个选项",
      `${optionsBefore}→${afterSubmit.options}`);
    check(afterSubmit.selected === createdId, "创建后下拉自动选中新对象",
      `${afterSubmit.selected} / ${createdId}`);
    check(afterSubmit.drawerOpen === false, "创建后抽屉关闭");

    // P4：对象头「表格浏览」直达问答明细表格视图
    await evaluate(`document.getElementById('tableBrowseBtn').click()`);
    await sleep(900);
    const browse = await evaluate(`({
      tab: new URLSearchParams(location.search).get('tab'),
      view: new URLSearchParams(location.search).get('view'),
      hasTable: !!document.querySelector('#ansList table'),
      btnOn: (function () { var b = document.querySelector('.ans-view [data-view=table]'); return b && b.classList.contains('on'); })(),
    })`);
    check(browse.tab === "answers" && browse.view === "table", "表格浏览切到问答明细表格视图",
      `tab=${browse.tab} view=${browse.view}`);
    // 新建对象没有答案数据，表格区会渲染空提示而不是 <table>——
    // 这里守的是「视图切换生效」（按钮高亮 + 有内容区），不强制表格行存在。
    check(browse.btnOn, "表格视图按钮高亮（新建对象可无数据）", `on=${browse.btnOn}`);

    // 10. 点 UI「删除」按钮直接删掉临时对象——无确认框、一次点击即生效。
    await evaluate(`document.getElementById('deleteBtn').click()`);
    await sleep(1500);
    const afterUiDelete = (await api('/v1/trackers')).data;
    const stillExists = (afterUiDelete.items || []).some((t) => t.id === createdId);
    check(!stillExists, "点删除直接删掉（无二次确认）", stillExists ? "仍存在" : "已删除");
    createdId = null; // 已由 UI 删除，finally 不必再调接口清理
  } finally {
    if (createdId) {
      const del = await api(`/v1/trackers/${createdId}`, { method: "DELETE" });
      check(del.status === 204, "清理临时对象（DELETE 204）", `HTTP ${del.status}`);
    }
    const finalList = (await api('/v1/trackers')).data;
    check((finalList.items || []).length === optionsBefore,
      "清理后 tracker 数回到原值", `${(finalList.items || []).length} 个`);
  }

  // 9. 首页下钻抽屉：点指标卡片 → 抽屉打开 → 真加载出样本表（非零行、带分页）
  await send("Page.navigate", { url: `${BASE}/` });
  await sleep(4000);
  const cards = await evaluate(`document.querySelectorAll('#cards [data-metric]').length`);
  check(cards >= 6, "首页指标卡片可下钻", `${cards} 个`);

  await evaluate(`document.querySelector('#cards [data-metric]').click()`);
  await sleep(1500);
  const drill = await evaluate(`({
    show: document.getElementById('drawer').classList.contains('show'),
    hidden: document.getElementById('drawer').getAttribute('aria-hidden'),
    title: document.getElementById('drawerTitle').textContent.trim(),
    sub: document.getElementById('drawerSub').textContent,
    rows: document.querySelectorAll('#drawerBody tbody tr').length,
    hasError: !!document.querySelector('#drawerBody .notice.error'),
    hasPager: !!document.querySelector('#drawerBody [data-pager], #drawerBody .pager'),
  })`);
  check(drill.show === true && drill.hidden === "false", "点卡片打开下钻抽屉");
  check(drill.title === "提及率", "抽屉标题 = 所点指标", drill.title);
  check(/分母\s+\d+\s+条/.test(drill.sub) && !drill.hasError,
    "抽屉加载真接口口径（分母解析成功、无错误条）", drill.sub.slice(0, 50));
  check(drill.rows > 0, "抽屉渲染出样本行（不是空壳）", `${drill.rows} 行`);
  check(drill.hasPager === true, "抽屉样本带分页条");

  // 10. 关闭抽屉：按钮关闭后 aria-hidden 复位
  await evaluate(`document.getElementById('drawerClose').click()`);
  await sleep(300);
  check(await evaluate(`document.getElementById('drawer').getAttribute('aria-hidden') === 'true'`) === true,
    "关闭按钮关掉下钻抽屉");

  // 11. 口径说明抽屉：另一个入口，真加载出定义表与规则清单
  await evaluate(`document.getElementById('methodBtn').click()`);
  await sleep(1200);
  const method = await evaluate(`({
    show: document.getElementById('drawer').classList.contains('show'),
    title: document.getElementById('drawerTitle').textContent.trim(),
    sub: document.getElementById('drawerSub').textContent,
    rows: document.querySelectorAll('#drawerBody tbody tr').length,
    rules: document.querySelectorAll('#drawerBody li').length,
  })`);
  check(method.show === true && method.title === "口径说明", "口径按钮打开抽屉", method.title);
  check(/口径版本\s+v?\d/.test(method.sub) && method.rows >= 3 && method.rules >= 3,
    "口径抽屉加载定义表与规则（非空壳）", `${method.rows} 行 / ${method.rules} 规则`);

  // 12. 报告详情打印：动态取一份真报告 id（不写死，换库也能跑）
  const reportId = await evaluate(`
    (async function () {
      var ts = await (await fetch('/v1/trackers')).json();
      var tid = (ts.items || [])[0].id;
      var rs = await (await fetch('/v1/trackers/' + tid + '/reports')).json();
      return (rs.items || rs)[0].id;
    })()
  `);
  await send("Page.navigate", { url: `${BASE}/report/${reportId}` });
  await sleep(3500);
  const report = await evaluate(`({
    panels: document.querySelectorAll('#content .panel').length,
    cards: document.querySelectorAll('#content .card').length,
    h2: document.querySelector('#content h2') ? document.querySelector('#content h2').textContent : '',
    hasError: !!document.querySelector('#content .notice.error'),
  })`);
  check(report.panels >= 3 && report.cards >= 3 && !report.hasError,
    "报告详情加载出真快照（正文 panel + 概览卡）", `${report.panels} panel / ${report.cards} card`);
  check(report.h2.length > 0, "报告标题非空", report.h2.slice(0, 30));

  const beforePrint = await evaluate(`window.__printCount`);
  await evaluate(`document.getElementById('printBtn').click()`);
  await sleep(300);
  const afterPrint = await evaluate(`window.__printCount`);
  check(beforePrint === 0 && afterPrint === 1,
    "点「打印 / 导出 PDF」真的调用 window.print", `计数 ${beforePrint}→${afterPrint}`);

  // 12.5 采集健康：从接口拿真实 run 数，验证页面任务表渲染出同样多的行——
  // P6 是新接口，只验「有表格」会因空壳假绿；必须行数与接口一致、进度格式正确。
  await send("Page.navigate", { url: `${BASE}/monitor?tab=health` });
  await sleep(4000);
  const runsApi = (await api(
    '/v1/trackers/11111111-1111-1111-1111-111111111111/runs?from=2026-11-01&to=2026-11-30'
  )).data;
  const apiCount = (runsApi.items || []).length;
  const runsUi = await evaluate(`(function () {
    var rules = Array.from(document.querySelectorAll('#tabBody .rule'))
      .filter(function (e) { return e.textContent.indexOf('采集任务') >= 0; });
    if (!rules.length) return { found: false };
    var sib = rules[0].nextElementSibling;
    var rows = sib && sib.classList.contains('table-wrap')
      ? Array.from(sib.querySelectorAll('tbody tr')).map(function (tr) {
          return Array.from(tr.querySelectorAll('td')).map(function (c) { return c.textContent.trim(); });
        }) : [];
    return {
      found: true,
      label: rules[0].textContent.trim(),
      rows: rows,
      failedNotice: document.getElementById('tabBody').textContent.indexOf('采集任务列表暂时读取失败') >= 0,
    };
  })()`);
  check(runsUi.found && !runsUi.failedNotice, "采集健康页渲染出采集任务区块、无读取失败提示");
  check(runsUi.rows && runsUi.rows.length === apiCount,
    "采集任务行数 = 接口真实 run 数", `页面 ${runsUi.rows ? runsUi.rows.length : 0} / 接口 ${apiCount}`);
  check(/采集任务（\d+ 次）/.test(runsUi.label || ""), "任务区块标题带真实次数", runsUi.label || "无");
  check(runsUi.rows && runsUi.rows.length > 0 && runsUi.rows.every(
    (cols) => cols.length === 6 && /^\d+\/\d+$|^—$/.test(cols[3])
  ), "每行 6 列、进度为 成功/总数 格式",
    runsUi.rows && runsUi.rows[0] ? runsUi.rows[0].join(" | ") : "无行");

  // 13. 设置页删除不弹确认：确认弹窗整体移除，别名/竞品删除按钮仍可点。
  //     真删除会写库，不在演示对象上跑；删除直连行为已由第 10 步临时对象覆盖。
  await send("Page.navigate", { url: `${BASE}/settings` });
  await sleep(3500);
  const aliasButtons = await evaluate(`document.querySelectorAll('#aliases [data-alias]').length`);
  check(aliasButtons > 0, "设置页加载出别名删除按钮", `${aliasButtons} 个`);
  check(await evaluate(`!document.getElementById('confirmDialog')`), "设置页确认弹窗已移除");
  check(await evaluate(`document.querySelectorAll('#competitors [data-competitor]').length > 0`),
    "竞品删除按钮仍在");

  check(errors.length === 0, "全程无 JS 异常", errors.join("; "));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL INTERACTION CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  console.error("ERROR", e.message);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
}
