// 给演示对象(辽宁辽征·律所)录入一份【明确标注演示】的完整资料。
// 目的：让「已建待用」的台账/表一二三/落地页真正有内容可核对。
// 边界：只写演示对象 TID，绝不碰真实试点对象；字段里带"演示"标识，不冒充真实客户。
// 可重复运行（幂等：每次覆盖同一对象同一份资料）。
// 用法：先 python backend/run.py，再 node backend/scripts/seed_demo_profile.mjs
// 换端口：GEO_BASE=http://127.0.0.1:8123 node backend/scripts/seed_demo_profile.mjs
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
const BASE = process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = Number(process.env.GEO_CDP_PORT || 9485);
const TID = "11111111-1111-1111-1111-111111111111"; // 演示对象
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].filter(existsSync)[0];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP}/geo-seeddemo-cdp-${Date.now()}`, "about:blank"], { stdio: "ignore" });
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
  await send("Page.navigate", { url: BASE + "/login" });
  await sleep(2000);
  if (await ev(`location.pathname`) === "/login") {
    await ev(`(function(){document.querySelector('input[name=email]').value='demo@example.com';
      document.querySelector('input[name=password]').value='geo-demo-2026';
      document.querySelector('form').submit();return true})()`);
    await sleep(2200);
  }
  await send("Page.navigate", { url: BASE + "/settings" });
  await sleep(2500);

  // 明确标注演示：负责人写「演示_运营」，官网用 example.com，简介注明演示
  const payload = {
    settings: {
      service: {
        package: "演示套餐（内部演示，非真实客户）",
        price: "12800",
        start_date: "2026-11-01",
        owner: "演示_运营",
        phone: "400-DEMO-000",
        website: "https://demo.law.example.com",
      },
      assets: {
        table1: {
          intro: "【演示资料】辽宁辽征律师事务所（虚构示例，仅用于系统演示）：专注刑事辩护、婚姻家事与交通事故。",
          cases: ["【演示】王某涉嫌故意伤害案不起诉", "【演示】张某离婚财产分割案胜诉", "【演示】李某交通事故赔偿案获赔"],
          honors: "【演示】示例荣誉：市级优秀律师事务所（虚构）",
          expertise: "【演示】刑事辩护 / 婚姻家事 / 交通事故",
          photos: "演示照片见资料归档页（占位图，非真实律所实景）",
        },
        table2: { accounts: [
          { platform: "演示_公众号", name: "辽征律所示例号" },
          { platform: "演示_知乎", name: "辽征律所示例机构号" },
        ] },
        table3: { geo_words: "沈阳律所,刑事辩护,离婚,交通事故,遗产继承" },
      },
    },
  };
  const status = await ev(`(async function(){
    var csrf=(document.cookie.match(/(?:^|;\\s*)geo_csrf=([^;]+)/)||[])[1]||'';
    var r=await fetch('/v1/trackers/${TID}',{method:'PATCH',
      headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:${JSON.stringify(JSON.stringify(payload))}});
    return r.status; })()`);
  check(status === 200, "台账+表一二三写入（浏览器带cookie）", String(status));

  // 回读验证
  const detail = await ev(`(async function(){var d=await(await fetch('/v1/trackers/${TID}')).json();return d.settings||{}})()`);
  check(detail.service && detail.service.package.includes("演示"), "台账 service 落库", JSON.stringify(detail.service).slice(0, 80));
  check(detail.assets && detail.assets.table1.intro.includes("演示"), "表一简介落库", (detail.assets?.table1?.intro || "").slice(0, 50));
  check(detail.assets && detail.assets.table2.accounts.length === 2, "表二账号落库", String(detail.assets?.table2?.accounts?.length));
  check(detail.assets && detail.assets.table3.geo_words.includes("刑事辩护"), "表三词落库", detail.assets?.table3?.geo_words || "");

  // 落地页公开读（未登录）
  const site = await ev(`(async function(){var r=await fetch('/site/${TID}/data');return r.json()})()`);
  check(site.phone === "400-DEMO-000", "落地页读到台账电话", site.phone);
  check((site.intro || "").includes("演示"), "落地页读到表一简介", (site.intro || "").slice(0, 40));

  const failed = results.filter((x) => !x).length;
  console.log(failed === 0 ? "\nALL DEMO PROFILE SEED CHECKS PASSED" : `\n${failed} FAILED`);
  process.exitCode = failed === 0 ? 0 : 1;
} catch (e) { console.error("ERROR", e.message); process.exitCode = 1; }
finally { try { ws?.close(); } catch {} chrome.kill(); }
