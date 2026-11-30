// E2E：分问题表现里点问题 → 直接落到该问题的答案明细；返回保留 focus。
// 同时验证口径说明（长尾是什么、为什么"样本少·待积累"）和品牌直报问题已修正。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch、可读异常首行、捕获 JS 异常。
// 用法：node backend/scripts/questiondetailcheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9498;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(existsSync)[0];
// 对象名不写死：「勋证」是旧演示库的品牌名，换库后找不到 → meta 为 null，
// 后面所有断言连锁失败（看起来像问题详情页坏了）。
// 默认取第一个监控对象，要指定就传 GEO_TRACKER_NAME（按名称子串匹配）。
const TRACKER_NAME = process.env.GEO_TRACKER_NAME || "";
// 这两种问法曾经在演示库里被清理掉：品牌直报式提问、改名后的重复问题。
// 保留为断言黑名单——无论换哪个库，它们都不该出现在问题列表里。
const BAD = ["辽宁勋证律师事务所怎么样", "辽宁律师事务所哪家比较好"];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-qdetail-${Date.now()}`,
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
async function login() {
  await send("Page.navigate", { url: BASE + "/" }); await sleep(2400);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") jsErrors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "js").split("\n")[0]);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  await login();

  // 浏览器内取对象与问题 id（带 cookie），不要用 Node fetch——Node 侧会 401。
  // 对象按名称子串匹配；没指定就取第一个（不再要求名字含「勋证」）。
  const meta = await ev(`(async function(){
    var ts = await (await fetch('/v1/trackers')).json();
    var items0 = ts.items || [];
    var want = ${JSON.stringify(TRACKER_NAME)};
    var t = want
      ? items0.filter(function(x){ return x.name && x.name.indexOf(want) >= 0; })[0]
      : items0[0];
    if(!t) return null;
    var qs = await (await fetch('/v1/trackers/'+t.id+'/questions')).json();
    var items = qs.items||[];
    var q = items.filter(function(x){return x.tier === 'core'})[0];
    return {tid:t.id, tname:t.name, qid:q?q.id:'', text:q?q.text:'', total:items.length,
            all:items.map(function(x){return x.text}), summary:qs.summary};
  })()`);
  check(!!meta && !!meta.tid, "找到监控对象", JSON.stringify(meta && (meta.tname || meta.tid)));
  check(!!meta && meta.all.every(function(x){return BAD.indexOf(x) < 0}),
    "品牌直报问题与改名后的重复问题都已删除", JSON.stringify(meta && meta.all));
  // 问题数不写死 9：那个数字是某次清理后的快照，换库/加问题后必然不符。
  // 真正要守的是：items 长度与 summary 自报的 total 一致（接口内部不打架）。
  check(!!meta && meta.total > 0
        && (!meta.summary || meta.summary.total === meta.total
            || (meta.summary.core + meta.summary.long_tail) === meta.total),
    "问题数与 summary 口径一致", JSON.stringify(meta && meta.summary) + ` items=${meta && meta.total}`);
  check(!!meta && !!meta.qid, "仍有可测的核心问题", JSON.stringify(meta && meta.text));
  if (!meta || !meta.qid) throw Error("前置数据不满足，停止后续断言");

  await send("Page.navigate", { url: BASE + "/monitor?tracker=" + encodeURIComponent(meta.tid) });
  await sleep(2800);

  // 1) 看板：问题名可点、口径说明在、品牌直报标记消失
  const board = await ev(`(function(){
    var a=[...document.querySelectorAll('.q-link')].filter(function(x){return x.textContent.indexOf(${JSON.stringify(meta.text)})>=0})[0];
    var links=[...document.querySelectorAll('.q-link')];
    return {
      count: links.length,
      href: a?a.getAttribute('href'):'',
      legend: (document.querySelector('.q-legend')||{}).textContent||'',
      flagged: document.querySelectorAll('.tag.warn').length,
      rows: [...document.querySelectorAll('.q-link')].map(function(x){return x.textContent.trim()})
    };
  })()`);
  check(board.count > 0, "分问题表现里的问题名是链接", String(board.count));
  check(board.href.indexOf("tab=answers") >= 0 && board.href.indexOf("focus=" + meta.qid) >= 0,
    "问题链接带 answers 页签与 question_id", board.href);
  check(board.legend.indexOf("长尾") >= 0 && board.legend.indexOf("每天 1 次") >= 0,
    "长尾含义与采样频次有说明", board.legend.slice(0, 120));
  check(board.legend.indexOf("min_samples") >= 0 || board.legend.indexOf("样本少于") >= 0,
    "解释了为什么显示样本少", board.legend.slice(0, 120));
  check(board.flagged === 0, "改后没有品牌直报警告", String(board.flagged));

  // 2) 点击问题 → 直接落到答案页签并锁定该问题
  await ev(`(function(){
    var a=[...document.querySelectorAll('.q-link')].filter(function(x){return x.textContent.indexOf(${JSON.stringify(meta.text)})>=0})[0];
    if(a) a.click(); return !!a;
  })()`);
  await sleep(3000);
  const detail = await ev(`(function(){
    var sel=document.getElementById('qSelect');
    return {
      search: location.search,
      banner: (document.querySelector('.q-detail')||{}).textContent||'',
      selected: sel?sel.value:'',
      ansMeta: (document.getElementById('ansMeta')||{}).textContent||'',
      hasAnswerLink: !!document.querySelector('a[href*="/answer/"]')
    };
  })()`);
  check(detail.search.indexOf("tab=answers") >= 0 && detail.search.indexOf("focus=" + meta.qid) >= 0,
    "点击后 URL 锁定 tab 与该问题", detail.search);
  check(detail.banner.indexOf(meta.text) >= 0, "答案页签显示该问题详情", detail.banner.slice(0, 100));
  check(detail.selected === meta.qid, "问题下拉选中被点击的那条", detail.selected);
  check(/^\d+ 条答案$/.test(detail.ansMeta.trim()), "该问题的答案列表已加载", detail.ansMeta);

  // 3) 从这条问题点进证据详情 → 返回按钮应回到 monitor 且保留 focus
  if (detail.hasAnswerLink) {
    await ev(`(function(){var a=document.querySelector('a[href*="/answer/"]');if(a)a.click();return !!a})()`);
    await sleep(2600);
    const back = await ev(`(function(){var b=document.getElementById('backBtn');return b?b.getAttribute('href'):''})()`);
    check(back.indexOf("/monitor") >= 0 && back.indexOf("focus=" + meta.qid) >= 0,
      "证据详情返回按钮带回问题详情位置", back);
    await ev(`(function(){var b=document.getElementById('backBtn');if(b)b.click();return true})()`);
    await sleep(2600);
    const returned = await ev(`(function(){return {path:location.pathname,search:location.search,
      banner:(document.querySelector('.q-detail')||{}).textContent||''}})()`);
    check(returned.path === "/monitor" && returned.search.indexOf("focus=" + meta.qid) >= 0,
      "返回后仍在 monitor 且 focus 保留", returned.path + returned.search);
    check(returned.banner.indexOf(meta.text) >= 0, "返回后问题详情条还在", returned.banner.slice(0, 80));
  } else {
    check(false, "该问题有可点开的证据详情", "列表里没有答案链接");
  }

  check(jsErrors.length === 0, "无 JS 异常", jsErrors.slice(0, 2).join(" | "));
  console.log(`\n${pass}/${pass + fail} PASSED`);
  if (fail) process.exitCode = 1;
} catch (e) { console.error("ERR " + String(e.message).split("\n")[0]); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
