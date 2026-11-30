// E2E：左下角「修改密码」真点一遍——错误旧密码被拒、正确旧密码改密成功、
// 改完还能用新密码接口自证。测试结束必须把密码改回 admin123，否则其它脚本全红。
// 遵守项目 E2E 规则：自动登录、浏览器内 fetch、可读异常首行。
// 用法：node backend/scripts/passwordcheck.mjs [BASE]
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
// 端口优先级：命令行参数 > GEO_BASE > 默认 8123（统一约定，批量跑脚本靠它）。
const BASE = process.argv[2] || process.env.GEO_BASE || "http://127.0.0.1:8123";
const PORT = 9521;
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(existsSync)[0];
const TEMP = "e2e-temp-2026";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-sandbox",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${process.env.TEMP || "/tmp"}/geo-pwd-${Date.now()}`,
  "about:blank"], { stdio: "ignore" });
let pass = 0, fail = 0, jsErrors = [], changed = false, restored = false;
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
async function changeViaApi(current, next) {
  return await ev(`(async function(){
    var m=document.cookie.match(/(?:^|;\s*)geo_csrf=([^;]+)/);
    var res=await fetch('/v1/auth/change-password',{method:'POST',
      headers:{'Content-Type':'application/json','X-CSRF-Token':m?decodeURIComponent(m[1]):''},
      body:JSON.stringify({current_password:${JSON.stringify(current)},new_password:${JSON.stringify(next)}})});
    return {status:res.status,data:await res.json().catch(function(){return {}})};
  })()`);
}
async function login(password) {
  await send("Page.navigate", { url: BASE + "/login" }); await sleep(1800);
  // 前置检查：改密码流程必须走登录页，要求实例**开着鉴权**。
  // 免鉴权实例下 /login 会 302 回首页，页面上没有表单，
  // 直接 querySelector(...).value 会抛 TypeError——那不是改密坏了，是跑错实例。
  const hasForm = await ev(`!!document.querySelector('input[name=email]')`);
  if (!hasForm) {
    console.log("SKIP  需要开鉴权的实例才有登录表单；当前 /login 没有 input[name=email]。");
    console.log("      跑法：GEO_AUTH_REQUIRED=1 python backend/run.py --no-browser");
    const skip = new Error("SKIP: 实例未开鉴权");
    skip.skip = true;
    throw skip;
  }
  await ev(`(function(){
    document.querySelector('input[name=email]').value='admin';
    document.querySelector('input[name=password]').value=${JSON.stringify(password)};
    document.querySelector('form').submit(); return true;
  })()`);
  await sleep(2000);
}
try {
  ws = new WebSocket(await target());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data);
    if (m.method === "Runtime.exceptionThrown") jsErrors.push(String(m.params?.exceptionDetails?.exception?.description || m.params?.exceptionDetails?.text || "js").split("\n")[0]);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p.resolve(m.result); } };
  await send("Page.enable"); await send("Runtime.enable");
  await login("admin123");

  await send("Page.navigate", { url: BASE + "/" }); await sleep(2600);
  const ui = await ev(`(function(){
    var b=document.getElementById('changePwdBtn');
    var d=document.getElementById('pwdDialog');
    return {hasBtn:!!b, label:b?b.textContent.trim():'', hasDialog:!!d,
      open:d?d.open:false};
  })()`);
  check(ui.hasBtn && ui.label === "修改密码", "左下角有修改密码按钮", JSON.stringify(ui));
  check(ui.hasDialog && ui.open === false, "弹层存在且默认关闭", JSON.stringify(ui));

  await ev(`document.getElementById('changePwdBtn').click()`); await sleep(400);
  const opened = await ev(`document.getElementById('pwdDialog').open`);
  check(opened === true, "点按钮弹层打开", String(opened));

  // 错误旧密码：必须报错且弹层不关
  await ev(`(function(){
    document.getElementById('pwdCurrent').value='wrong-password';
    document.getElementById('pwdNew').value=${JSON.stringify(TEMP)};
    document.getElementById('pwdConfirm').value=${JSON.stringify(TEMP)};
    document.querySelector('#pwdForm button[type=submit]').click(); return true;
  })()`);
  await sleep(900);
  const bad = await ev(`(function(){return {
    err:document.getElementById('pwdError').textContent.trim(),
    open:document.getElementById('pwdDialog').open};})()`);
  check(bad.err.indexOf("当前密码不正确") >= 0 && bad.open === true,
    "旧密码错误被拒且弹层保持打开", JSON.stringify(bad));

  // 两次输入不一致：前端直接拦，不发请求
  await ev(`(function(){
    document.getElementById('pwdCurrent').value='admin123';
    document.getElementById('pwdConfirm').value='mismatch-2026';
    document.querySelector('#pwdForm button[type=submit]').click(); return true;
  })()`);
  await sleep(400);
  const mismatch = await ev(`document.getElementById('pwdError').textContent.trim()`);
  check(mismatch.indexOf("不一致") >= 0, "两次新密码不一致被前端拦住", mismatch);

  // 正确改密
  await ev(`(function(){
    document.getElementById('pwdCurrent').value='admin123';
    document.getElementById('pwdNew').value=${JSON.stringify(TEMP)};
    document.getElementById('pwdConfirm').value=${JSON.stringify(TEMP)};
    document.querySelector('#pwdForm button[type=submit]').click(); return true;
  })()`);
  await sleep(1200);
  const ok = await ev(`(function(){return {
    err:document.getElementById('pwdError').textContent.trim(),
    open:document.getElementById('pwdDialog').open,
    toast:(document.querySelector('.pwd-toast')||{}).textContent||''};})()`);
  check(ok.err === '' && ok.open === false && ok.toast.indexOf('密码已修改') >= 0,
    "改密成功、弹层关闭并提示", JSON.stringify(ok));
  changed = true;

  // 自证：新密码能改回旧密码（也顺便恢复环境）
  const back = await changeViaApi(TEMP, "admin123");
  check(back.status === 200 && back.data?.ok === true,
    "新密码可用于接口并已恢复原密码", JSON.stringify(back));
  restored = true;
  changed = false;

  check(jsErrors.length === 0, "无 JS 异常", jsErrors.slice(0, 2).join(" | "));
  console.log(`\n${pass}/${pass + fail} PASSED`);
  if (fail) process.exitCode = 1;
} catch (e) {
  if (e.skip) { process.exitCode = 2; }
  else { console.error("ERR " + String(e.message).split("\n")[0]); process.exitCode = 1; }
}
finally {
  // 无论断言如何，不能把演示环境密码留在临时值上。
  if (changed && !restored) {
    try { const r = await changeViaApi(TEMP, "admin123"); console.log("恢复密码：" + r.status); }
    catch (e) { console.error("恢复密码失败，请手动执行：" + e.message); process.exitCode = 1; }
  }
  try { ws?.close(); } catch {} chrome.kill();
}
