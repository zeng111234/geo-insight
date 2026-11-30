// 内容工作室布局 E2E：文章列表紧凑表格 + 发布通道分步折叠收纳。
// 用户反馈：文章将来几百个，堆 chip 泡泡不行；发布通道太臃肿。
// 改法：文章行改成表格行（标题|状态|更新时间|发布数，保留 .chip/.tag 兼容筛选E2E）；
// 发布通道默认只显已连接可发布渠道+发布按钮，添加账号/未连接渠道/长说明收进
// 「管理渠道」details。渠道 DOM 仍全在 #channels 内（multichannelcheck 依赖全量计数）。
// 用法：先起服务，再 node backend/scripts/studiolayoutcheck.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8134 node backend/scripts/studiolayoutcheck.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9531);
const EMAIL = process.env.GEO_EMAIL || "admin";
const PASSWORD = process.env.GEO_PASSWORD || "admin123";
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-studio-layout-${Date.now()}`, "about:blank"], { stdio: "ignore" });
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
  if (r.exceptionDetails) {
    const d = r.exceptionDetails;
    throw new Error(String(d.exception?.description || d.text || "eval error").split("\n")[0]);
  }
  return r.result.value; }
const results = [];
const check = (ok, label, extra = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${label}${extra ? ` (${extra})` : ""}`); };
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) {
    const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  const errors = [];
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text || "exception"); });

  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1800);
  if (await evaluate("location.pathname") === "/login") {
    await evaluate(`(function(){
      document.querySelector('input[name=email]').value=${JSON.stringify(EMAIL)};
      document.querySelector('input[name=password]').value=${JSON.stringify(PASSWORD)};
      document.querySelector('form').submit(); return true;
    })()`);
    await sleep(2000);
  }
  await send("Page.navigate", { url: BASE + "/studio?tracker=11111111-1111-1111-1111-111111111111" });
  await sleep(2800);
  check(await evaluate("location.pathname") === "/studio", "进入内容工作室", await evaluate("location.pathname"));

  // ===== 文章列表：紧凑表格 =====
  const art = await evaluate(`(function(){
    var bar=document.querySelector('#articleBar');
    var head=bar.querySelector('.article-th');
    var chips=Array.from(bar.querySelectorAll('.article-chips .chip'));
    var first=chips[0];
    return {
      hasHead:!!head,
      headCols:head?Array.from(head.children).map(function(x){return x.textContent.trim()}):[],
      rowCount:chips.length,
      firstCells:first?Array.from(first.children).map(function(x){return x.textContent.trim()}):[],
      firstClass:first?first.className:'',
      chipRadius:first?getComputedStyle(first).borderRadius:'',
      chipDisplay:first?getComputedStyle(first).display:'',
      hasTag:!!(first&&first.querySelector('.tag'))
    };
  })()`);
  check(art.hasHead, "有表头行", JSON.stringify(art.headCols));
  check(JSON.stringify(art.headCols) === JSON.stringify(["标题", "状态", "更新时间", "发布"]), "表头4列", JSON.stringify(art.headCols));
  // 一页最多 10 行：文章总数不足 10 时满页渲染不出来（演示库 9 篇），
  // 写死 ===10 会变成「数据不够」的假红。守的是分页上限这个契约。
  check(art.rowCount > 0 && art.rowCount <= 10, "每页最多10行（用户要10个一页选页）", String(art.rowCount));
  check(art.firstCells.length === 4, "每行4列（标题/状态/时间/发布）", JSON.stringify(art.firstCells));
  check(art.firstClass.indexOf("chip") >= 0 && art.hasTag, "保留 .chip/.tag 兼容筛选E2E", art.firstClass);
  check(art.chipDisplay === "grid", "文章行是表格grid而非胶囊", art.chipDisplay);
  check(art.chipRadius === "0px", "不再是圆角泡泡", art.chipRadius);

  // ===== 发布通道：分步折叠收纳 =====
  const pub = await evaluate(`(function(){
    var manage=document.querySelector('#channelManage');
    var box=document.querySelector('#channels');
    var all=Array.from(box.querySelectorAll('.channel'));
    var visible=all.filter(function(c){return getComputedStyle(c).display!=='none'});
    var ready=all.filter(function(c){return c.classList.contains('is-ready')});
    return {
      hasManage:!!manage, manageOpen:manage?manage.open:null,
      allCount:all.length, visibleCount:visible.length, readyCount:ready.length,
      visibleAllReady:visible.every(function(c){return c.classList.contains('is-ready')}),
      hasAddInDetails:!!(manage&&manage.querySelector('#addAccountBtn')),
      hasPublishBtn:!!document.querySelector('#publishBtn'),
      manageCountText:(document.querySelector('#manageCount')||{}).textContent||'',
      accountPicks:box.querySelectorAll('.account-pick').length,
      // 长 URL（微信那条含 token 的 94 字符）不该原样铺在卡片上
      hasLongUrl:box.innerText.indexOf('token=')>=0 || box.innerText.indexOf('cgi-bin/home')>=0,
      btnWrap:getComputedStyle((box.querySelector('.actions button')||document.body)).whiteSpace,
      noteTexts:Array.from(box.querySelectorAll('.article-cell-muted')).map(function(x){return x.textContent.trim()})
    };
  })()`);
  check(pub.hasManage && pub.manageOpen === false, "管理渠道区默认折叠", String(pub.manageOpen));
  check(pub.allCount >= 5, "所有渠道DOM都在#channels内（E2E全量计数兼容）", String(pub.allCount));
  check(pub.visibleAllReady && pub.visibleCount === pub.readyCount,
    "默认只显已连接可发布渠道", `可见${pub.visibleCount}/已连接${pub.readyCount}`);
  check(pub.hasAddInDetails, "添加账号收进折叠区", "");
  check(pub.hasPublishBtn, "发布按钮仍可见", "");
  check(/账号 \/ \d+ 个平台，已连接/.test(pub.manageCountText), "折叠摘要显示账号/平台/已连接数", pub.manageCountText);
  check(pub.accountPicks === pub.allCount, "每个平台一个账号下拉", `${pub.accountPicks}/${pub.allCount}`);
  check(!pub.hasLongUrl, "长 URL/token 不原样铺在卡片上", String(pub.hasLongUrl));
  check(pub.btnWrap === "nowrap", "检测/连接按钮不换行", pub.btnWrap);

  // 展开管理区 → 全部渠道可见
  await evaluate(`document.querySelector('#channelManage').open=true`);
  await sleep(400);
  const expanded = await evaluate(`(function(){
    var box=document.querySelector('#channels');
    var all=Array.from(box.querySelectorAll('.channel'));
    return {showAll:box.classList.contains('show-all'),
      visible:all.filter(function(c){return getComputedStyle(c).display!=='none'}).length, total:all.length};
  })()`);
  check(expanded.showAll && expanded.visible === expanded.total,
    "展开管理区显示全部渠道", `${expanded.visible}/${expanded.total}`);

  // ===== 同平台多账号：走真 UI 加第二个搜狐账号，验证下拉选择（用 JSON.stringify 嵌值，避免模板转义坑）=====
  const TAG = "多账号测试" + Date.now().toString().slice(-6);
  await evaluate(`(function(){
    var s=document.querySelector('#addAccountPlatform');
    var o=[...s.options].find(function(x){return x.value==='sohu'});
    if(o)s.value='sohu';
    document.querySelector('#addAccountName').value=${JSON.stringify(TAG)};
    document.querySelector('#addAccountBtn').click(); return true;
  })()`);
  await sleep(2000);
  const newId = await evaluate(`(async function(){
    var d=await(await fetch('/v1/channels')).json();
    var c=(d.items||[]).find(function(x){return x.account_name===${JSON.stringify(TAG)}});
    return c?c.id:null;
  })()`);
  check(!!newId, "走UI加第二个搜狐账号成功", String(newId).slice(0, 8));
  const sohu = await evaluate(`(function(){
    var row=[...document.querySelectorAll('#channels .channel')].find(function(c){return c.dataset.platform==='sohu'});
    if(!row)return null;
    var sel=row.querySelector('.account-pick');
    return {opts:sel?[...sel.options].length:0,
      acctCount:row.querySelector('.acct-count')?.textContent||'',
      rowCount:document.querySelectorAll('#channels .channel').length};
  })()`);
  check(sohu && sohu.opts === 2, "搜狐下拉出现2个账号", sohu ? String(sohu.opts) : "null");
  check(sohu && sohu.acctCount.indexOf("2") >= 0, "显示2个账号标记", sohu ? sohu.acctCount : "");
  check(sohu && sohu.rowCount === 7, "仍按平台分组不堆卡片", sohu ? String(sohu.rowCount) : "");
  if (newId) {
    // 切换下拉到新账号，重绘后应保持选中
    await evaluate(`(function(){
      var row=[...document.querySelectorAll('#channels .channel')].find(function(c){return c.dataset.platform==='sohu'});
      var sel=row.querySelector('.account-pick');
      sel.value=${JSON.stringify(newId)}; sel.dispatchEvent(new Event('change',{bubbles:true}));
      return true;
    })()`);
    await sleep(500);
    const kept = await evaluate(`(function(){
      var row=[...document.querySelectorAll('#channels .channel')].find(function(c){return c.dataset.platform==='sohu'});
      return row.querySelector('.account-pick').value;
    })()`);
    check(kept === newId, "下拉切换后记住新账号", kept.slice(0, 8));
    // 清理测试账号（走接口，避免污染真实数据）
    await evaluate(`(async function(){
      var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
      await fetch('/v1/channels/${newId}',{method:'DELETE',headers:{'X-CSRF-Token':csrf}});
      return true;
    })()`);
  }

  check(errors.length === 0, "全程无 JS 异常", errors.join("; ").slice(0, 120));
  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL STUDIO LAYOUT CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
