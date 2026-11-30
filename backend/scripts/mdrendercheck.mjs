// 公共 markdown 渲染 E2E：答案详情页的真实采集答案 + 首页助手都用 markdown.js。
// 答案正文是真实采集证据——渲染只改显示排版（#/**/列表→标题/粗体/列表），
// 不改原文内容。这里验证两处都渲染、DOM 无残留标记、正文内容没丢、XSS 被挡。
// 用法：node backend/scripts/mdrendercheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9485);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
// 答案 ID 不写死：原来固定成旧演示库的三个 UUID，换库/重新 seed 后它们不存在，
// 页面打不开就报 {err:'no bubble'}，看起来像渲染坏了（和 d3aae9ce、citecheck 同一类坑）。
// 现在按正文特征动态找：带 ### / ** 的、带畸形表格（cell 拆行）的。
// 要指定就传 GEO_MD_ANSWER / GEO_TABLE_ANSWER / GEO_TABLE2_ANSWER。
let ANSWER_ID = process.env.GEO_MD_ANSWER || "";
let TABLE_ANSWER_ID = process.env.GEO_TABLE_ANSWER || "";
let TABLE2_ANSWER_ID = process.env.GEO_TABLE2_ANSWER || "";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-mdrender-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); const jsErrors = []; let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) { const d = r.exceptionDetails.exception?.description || r.exceptionDetails.text || "?"; throw new Error("浏览器执行失败: " + String(d).split("\n")[0].slice(0, 160)); } return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
async function ensureLogin(path) {
  await send("Page.navigate", { url: BASE + path });
  await sleep(2600);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';document.querySelector('input[name=password]').value='admin123';document.querySelector('form').submit();return true})()`);
    await sleep(2200);
    await send("Page.navigate", { url: BASE + path });
    await sleep(2600);
  }
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.method === "Runtime.exceptionThrown") { const d = m.params?.exceptionDetails; jsErrors.push(String(d?.exception?.description || d?.text || "js error").split("\n")[0]); } if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");

  // 1) 公共函数已加载
  await ensureLogin("/");
  check(await ev(`typeof renderMd === 'function'`) === true, "公共 renderMd 已加载", "");

  // 动态挑答案样本：按正文特征找，而不是认死 UUID。
  //   markdown 样本：正文同时含 '###' 与 '**'
  //   表格样本：正文含 '|' 且至少两行（表格残行/正常表格都算）
  if (!ANSWER_ID || !TABLE_ANSWER_ID || !TABLE2_ANSWER_ID) {
    const picked = await ev(`(async function(){
      var out = {md:'', tables:[]};
      var r = await fetch('/v1/trackers/11111111-1111-1111-1111-111111111111/answers?limit=300', {credentials:'include'});
      if (!r.ok) return out;
      var d = await r.json();
      for (const a of (d.items || [])) {
        var body = a.answer_text || a.text || a.body || '';
        if (!out.md && body.indexOf('###') >= 0 && body.indexOf('**') >= 0) out.md = a.id;
        var lines = body.split('\\n').filter(function(x){ return x.indexOf('|') >= 0; });
        if (lines.length >= 2 && out.tables.length < 2 && out.tables.indexOf(a.id) < 0) out.tables.push(a.id);
        if (out.md && out.tables.length >= 2) break;
      }
      return out;
    })()`);
    ANSWER_ID = ANSWER_ID || (picked && picked.md) || "";
    const t = (picked && picked.tables) || [];
    TABLE_ANSWER_ID = TABLE_ANSWER_ID || t[0] || "";
    TABLE2_ANSWER_ID = TABLE2_ANSWER_ID || t[1] || t[0] || "";
    console.log(`INFO  动态选中 md=${ANSWER_ID || "(未找到)"} table1=${TABLE_ANSWER_ID || "(未找到)"} table2=${TABLE2_ANSWER_ID || "(未找到)"}`);
  }
  if (!ANSWER_ID) {
    console.log("SKIP  库里找不到同时含 '###' 与 '**' 的答案正文；");
    console.log("      这是本脚本的验证对象，缺了不是渲染坏了——演示库里答案正文只有");
    console.log("      普通列表（'1.' 那种），markdown 标题/粗体样本原本来自真实采集。");
    console.log("      补样本：跑一次真实采集，或 GEO_MD_ANSWER=<id> 显式指定一条含标记的答案。");
    const skip = new Error("SKIP: 缺少 markdown 样本");
    skip.skip = true;
    throw skip;
  }
  if (!TABLE_ANSWER_ID) {
    console.log("SKIP  库里找不到带 '|' 的多行正文，无法验证畸形表格重组；");
    console.log("      表格样本同样来自真实采集。可用 GEO_TABLE_ANSWER=<id> 显式指定。");
    const skip2 = new Error("SKIP: 缺少表格样本");
    skip2.skip = true;
    throw skip2;
  }

  // 2) 答案详情页：真采集答案的 markdown 被渲染
  await ensureLogin("/answer/" + ANSWER_ID);
  const ans = await ev(`(function(){
    var b=document.querySelector('.bubble.ai');
    if(!b)return {err:'no bubble'};
    var body=b.querySelector('.md-body');
    return {
      hasBody:!!body,
      h4Count:b.querySelectorAll('h4').length,
      strongCount:b.querySelectorAll('strong').length,
      liCount:b.querySelectorAll('li').length,
      rawHash:b.textContent.indexOf('###')>=0||b.textContent.indexOf('# ')>=0,
      rawStar:b.textContent.indexOf('**')>=0,
      textLen:b.textContent.length
    };
  })()`);
  check(ans.hasBody === true, "答案正文用了 md-body 渲染", JSON.stringify(ans).slice(0, 90));
  check(ans.h4Count > 0, "### 标题渲染成 h4", "h4=" + ans.h4Count);
  check(ans.strongCount > 0, "**粗体** 渲染成 strong", "strong=" + ans.strongCount);
  check(ans.rawHash === false && ans.rawStar === false, "DOM 无残留 ### / ** 标记", "");
  check(ans.textLen > 100, "正文内容没丢", "len=" + ans.textLen);

  // 2b) 畸形 markdown 表格答案：| 分隔被拆成多行的表格要重组成真 <table>，无残留裸 |
  await ensureLogin("/answer/" + TABLE_ANSWER_ID);
  const tbl = await ev(`(function(){
    var b=document.querySelector('.bubble.ai');
    if(!b)return {err:'no bubble'};
    var t=b.querySelector('table.md-table');
    var bodyText=b.textContent;
    return {
      hasTable:!!t,
      thCount:t?t.querySelectorAll('th').length:0,
      rows:t?t.querySelectorAll('tbody tr').length:0,
      tdCount:t?t.querySelectorAll('td').length:0,
      firstCompany:t?t.querySelector('tbody td').textContent.slice(0,10):'',
      rawPipe:/<div>\\s*\\|/.test(b.innerHTML),
      hasStrong:b.querySelectorAll('strong').length>0
    };
  })()`);
  check(tbl.hasTable === true, "畸形表格被渲染成真 <table>", JSON.stringify(tbl).slice(0, 100));
  check(tbl.thCount === 3 && tbl.tdCount === 36 && tbl.rows === 12,
    "3 列 12 行 36 单元格重组正确", `th=${tbl.thCount} td=${tbl.tdCount} rows=${tbl.rows}`);
  check(tbl.firstCompany.indexOf("泓动") >= 0, "首行数据正确归位", tbl.firstCompany);
  check(tbl.rawPipe === false, "DOM 无残留裸 | 标记", String(tbl.rawPipe));
  check(tbl.hasStrong === true, "表格内 **粗体** 仍渲染", String(tbl.hasStrong));

  // 2c) 第二种畸形：句号被换行拆成 "。 | 广州" 残行，表格不能被截断、数据不能漏
  await ensureLogin("/answer/" + TABLE2_ANSWER_ID);
  const tbl2 = await ev(`(function(){
    var b=document.querySelector('.bubble.ai');
    if(!b)return {err:'no bubble'};
    var t=b.querySelector('table.md-table');
    var text=b.textContent;
    return {
      hasTable:!!t,
      thCount:t?t.querySelectorAll('th').length:0,
      rows:t?t.querySelectorAll('tbody tr').length:0,
      tdCount:t?t.querySelectorAll('td').length:0,
      hasCity:text.indexOf('广州（总部）')>=0,
      hasLast:text.indexOf('大洋GEO')>=0,
      rawPipe:/<div>\\s*[。.]?\\s*\\|/.test(b.innerHTML),
      cityInTable:t?t.textContent.indexOf('广州（总部）')>=0:false,
      // 流式输出把句号单独换行的残片，不该渲染成独立段落/列表项
      lonePunct:[...b.querySelectorAll('.md-body > div')].filter(function(d){
        return /^[。，、；：！？,.!?;:)\]]+$/.test(d.textContent.trim());
      }).length,
      lonePunctLi:[...b.querySelectorAll('.md-body li')].filter(function(li){
        return /^[。，、；：！？,.!?;:)\]]+$/.test(li.textContent.trim());
      }).length,
      h4Count:b.querySelectorAll('h4').length
    };
  })()`);
  check(tbl2.hasTable === true, "句号残行表格渲染成真 <table>", JSON.stringify(tbl2).slice(0, 100));
  check(tbl2.thCount === 3 && tbl2.tdCount === 36 && tbl2.rows === 12,
    "句号残行表格 3 列 12 行数据完整", `th=${tbl2.thCount} td=${tbl2.tdCount} rows=${tbl2.rows}`);
  check(tbl2.cityInTable === true && tbl2.hasLast === true,
    "所在地列与末行数据都在表格内", `city=${tbl2.cityInTable} last=${tbl2.hasLast}`);
  check(tbl2.rawPipe === false, "无残留裸 | 句号残行", String(tbl2.rawPipe));
  check(tbl2.lonePunct === 0 && tbl2.lonePunctLi === 0,
    "孤立句号残片不渲染成段落/列表项", `div=${tbl2.lonePunct} li=${tbl2.lonePunctLi}`);
  check(tbl2.h4Count >= 2, "正文标题仍正常渲染", "h4=" + tbl2.h4Count);

  // 3) 首页助手仍正常。助手已改为共享 assistant-ui.js（单一实现），
  //    旧的 assistantMessages 全局变量不存在了；这里验证新入口能打开且
  //    markdown 公共函数可用，正文渲染本身由上面第 1/2/4 段覆盖。
  await ensureLogin("/");
  const asst = await ev(`(function(){
    document.getElementById('assistantBtn').click();
    var log=document.getElementById('asstLog');
    return {hasUI:!!window.GEOAssistantUI, hasLog:!!log,
      drawerOpen:document.getElementById('drawer').getAttribute('aria-hidden')==='false',
      renderMd:typeof window.renderMd==='function'};
  })()`);
  check(asst.hasUI && asst.hasLog && asst.drawerOpen && asst.renderMd,
    "首页助手入口与 markdown 公共函数仍可用", JSON.stringify(asst).slice(0, 100));

  // 4) XSS 防线：公共函数先转义
  const xss = await ev(`(function(){
    var html=renderMd('<script>window.__mdpwn=1<\/script> **粗**');
    var box=document.createElement('div');box.innerHTML=html;document.body.appendChild(box);
    return {noScript:!box.querySelector('script'),notPwned:!window.__mdpwn,
      escaped:html.indexOf('&lt;script&gt;')>=0};
  })()`);
  check(xss.noScript && xss.notPwned && xss.escaped, "XSS 被转义不执行", JSON.stringify(xss));

  // 4b) 表格 cell 里的 XSS 也要被转义
  const tblXss = await ev(`(function(){
    var html=renderMd('| h |\\n| --- |\\n| <script>window.__tblpwn=1<\\/script> |');
    var box=document.createElement('div');box.innerHTML=html;document.body.appendChild(box);
    return {noScript:!box.querySelector('script'),notPwned:!window.__tblpwn};
  })()`);
  check(tblXss.noScript && tblXss.notPwned, "表格 cell 的 XSS 被挡", JSON.stringify(tblXss));

  check(jsErrors.length === 0, "无 JS 异常", jsErrors.slice(0, 1).join(""));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL MD RENDER CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) {
  if (e.skip) { process.exitCode = 2; }
  else { console.error("ERROR", e.message); process.exitCode = 1; }
}
finally { try { ws?.close(); } catch {} chrome.kill(); }
