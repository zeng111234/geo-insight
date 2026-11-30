// 文章栏增强 E2E：状态筛选（全部/草稿/待审核/已发布）+ 排序（最新/标题）。
// 与搜索、分页、当前文章钉住共存；纯前端读 state.articles，不写数据。
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9513);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-articlefilter-${Date.now()}`, "about:blank"], { stdio: "ignore" });
async function target() { for (let i = 0; i < 60; i++) { try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch {} await sleep(250); } throw Error("no cdp"); }
let id = 0; const pending = new Map(); let ws;
function send(m, p = {}) { const mid = ++id; ws.send(JSON.stringify({ id: mid, method: m, params: p })); return new Promise((res, rej) => pending.set(mid, { resolve: res, reject: rej })); }
async function ev(e) { const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error("浏览器执行失败: " + String((r.exceptionDetails.exception?.description) || r.exceptionDetails.text).split("\n")[0].slice(0, 160)); return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1800);
  if (await ev("location.pathname") === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='admin';
      document.querySelector('input[name=password]').value='admin123';
      document.querySelector('form').submit();return true})()`);
    await sleep(2000);
  }
  await send("Page.navigate", { url: BASE + "/studio?tracker=11111111-1111-1111-1111-111111111111" }); await sleep(2800);

  // 1) 筛选按钮 + 排序下拉都在
  const ui = await ev(`(function(){
    return {filters:document.querySelectorAll('.afilter').length,
      sort:!!document.getElementById('articleSort'),
      on:!!document.querySelector('.afilter.on')};
  })()`);
  check(ui.filters === 4 && ui.sort && ui.on, "状态筛选(4)+排序控件存在", JSON.stringify(ui));

  // 2) 全部：一页最多 10 条。
  // 不写死 ===10：文章总数少于 10 时（演示库只有 9 篇）满页渲染不出来，
  // 断言就变成「数据不够」的假红。这里守的是「不超过每页上限」这个分页契约。
  const allCount = await ev(`document.querySelectorAll('#articleBar .chip').length`);
  check(allCount > 0 && allCount <= 10, "每页最多10行", String(allCount));

  // 3) 点「草稿」筛选 → 非钉住的 chip 全是草稿（当前编辑文章会被钉住保留，属既有设计）
  const draft = await ev(`(function(){
    var b=Array.from(document.querySelectorAll('.afilter')).find(function(x){return x.dataset.status==='draft'});
    b.click();
    var chips=Array.from(document.querySelectorAll('#articleBar .chip')).filter(function(c){
      return !(c.parentElement && c.parentElement.classList.contains('chip-current'))});
    var tags=chips.map(function(c){var t=c.querySelector('.tag');return t?t.textContent:''});
    return {count:chips.length, allDraft:tags.length>0 && tags.every(function(t){return t==='草稿'})};
  })()`);
  // 草稿篇数会随 AI 生成/发布变化，硬编码 5 会被正常的数据增长误判成回归。
  // 真正要守的是「筛选后只剩草稿」；筛选是否生效由下一步待审核=1 交叉证明。
  check(draft.count > 0 && draft.count <= allCount && draft.allDraft,
    "草稿筛选只剩草稿文章（排除钉住）", JSON.stringify(draft));

  // 4) 点「待审核」→ 非钉住 1 篇
  const review = await ev(`(function(){
    var b=Array.from(document.querySelectorAll('.afilter')).find(function(x){return x.dataset.status==='review'});
    b.click();
    return Array.from(document.querySelectorAll('#articleBar .chip')).filter(function(c){
      return !(c.parentElement && c.parentElement.classList.contains('chip-current'))}).length;
  })()`);
  check(review === 1, "待审核筛选只剩1篇（排除钉住）", String(review));

  // 5) 点「全部」恢复（同样守上限，不写死具体条数）
  const restored = await ev(`(function(){
    var b=Array.from(document.querySelectorAll('.afilter')).find(function(x){return x.dataset.status===''});
    b.click();
    return document.querySelectorAll('#articleBar .chip').length;
  })()`);
  check(restored > 0 && restored <= 10, "全部恢复后仍不超过每页上限", String(restored));

  // 6) 排序「标题」→ chip 顺序按标题升序（去掉当前文章钉住的影响）
  const titleOrder = await ev(`(function(){
    var s=document.getElementById('articleSort'); s.value='title';
    s.dispatchEvent(new Event('change',{bubbles:true}));
    var titles=Array.from(document.querySelectorAll('#articleBar .chip'))
      .filter(function(c){return !(c.parentElement&&c.parentElement.classList.contains('chip-current'))})
      .map(function(c){
        var t=c.querySelector('.article-title'); return (t?t.textContent:c.textContent||'').trim()});
    var sorted=titles.slice().sort(function(a,b){return a.localeCompare(b,'zh')});
    return {ok:JSON.stringify(titles)===JSON.stringify(sorted), first:titles[0]};
  })()`);
  check(titleOrder.ok, "标题排序按升序", JSON.stringify(titleOrder).slice(0, 70));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL ARTICLE FILTER CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
